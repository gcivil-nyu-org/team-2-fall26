from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import models
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.text import Truncator

from .models import ContentReport, DirectMessage, FoodPost, FriendRequest, PostComment, SavedPost


@admin.register(FriendRequest)
class FriendRequestAdmin(admin.ModelAdmin):
    list_display = ['sender', 'recipient', 'status', 'created_at']
    list_filter = ['status']
    list_select_related = ['sender', 'recipient']


@admin.register(DirectMessage)
class DirectMessageAdmin(admin.ModelAdmin):
    list_display = ['id', 'sender', 'recipient', 'shares_post', 'shares_event', 'created_at']
    list_filter = ['created_at', 'shares_post', 'shares_event']
    list_select_related = ['sender', 'recipient']
    readonly_fields = ['sender', 'recipient', 'body', 'shared_post', 'shares_post', 'shared_event', 'shares_event', 'created_at']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class RemovalForm(forms.Form):
    # The reason is kept with the removal (#57), so there is always a record of why.
    reason = forms.CharField(
        label='Reason for removal',
        help_text='The author is told about the removal and sees this reason, so keep it clear and professional.',
        max_length=300,
        strip=True,
        widget=forms.Textarea(attrs={'rows': 3}),
        error_messages={
            'required': 'Say why this is being removed so the record is clear.',
            'max_length': 'The reason must be 300 characters or fewer.',
        },
    )


class StatusFilter(admin.SimpleListFilter):
    # #58: "visible" means what students can actually see, so content hidden
    # because its author's account is deactivated, or (for a comment) because
    # its post was removed, is not counted as visible.
    title = 'status'
    parameter_name = 'status'

    def lookups(self, request, model_admin):
        return [('visible', 'Visible to students'), ('hidden', 'Hidden by a deactivated account or removed post'), ('removed', 'Removed')]

    def queryset(self, request, queryset):
        visible = self.model_admin.visible()
        if self.value() == 'visible':
            return queryset.filter(pk__in=visible.values('pk'))
        if self.value() == 'hidden':
            return queryset.filter(removed_at__isnull=True).exclude(pk__in=visible.values('pk'))
        if self.value() == 'removed':
            return queryset.filter(removed_at__isnull=False)
        return queryset

    def __init__(self, request, params, model, model_admin):
        self.model_admin = model_admin
        super().__init__(request, params, model, model_admin)


class ReportedFilter(admin.SimpleListFilter):
    # #58: find content students have flagged.
    title = 'reported'
    parameter_name = 'reported'

    def lookups(self, request, model_admin):
        return [('yes', 'Reported by students'), ('no', 'Never reported')]

    def queryset(self, request, queryset):
        if self.value() not in ('yes', 'no'):
            return queryset
        field = 'post' if queryset.model is FoodPost else 'comment'
        reported = models.Exists(ContentReport.objects.filter(**{field: models.OuterRef('pk')}))
        return queryset.filter(reported) if self.value() == 'yes' else queryset.exclude(reported)


class RemovalAdminMixin:
    """#57: remove and restore community content from the admin.

    A removal hides the content from every student but keeps it, with who
    removed it, when and why, and every removal or restore is also written to
    its History. Content is never edited or hard-deleted here. Removing needs
    the model's `remove_<model>` permission, and always asks for confirmation
    and a reason first.
    """

    noun = 'item'  # "post" or "comment"
    remove_codename = ''  # e.g. 'remove_foodpost'
    change_form_template = 'admin/social/removal/change_form.html'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_remove_permission(self, request):
        return bool(request.user.is_active and request.user.has_perm(f'social.{self.remove_codename}'))

    @admin.display(description='Status', ordering='removed_at')
    def status(self, obj):
        if obj.is_removed:
            return 'Removed'
        reason = self.hidden_reason(obj)
        return f'Hidden ({reason})' if reason else 'Visible'

    @admin.display(description='Reports', ordering='_report_count')
    def report_count(self, obj):
        return obj._report_count

    def visible(self):
        """What students can see, as a queryset."""
        raise NotImplementedError  # pragma: no cover

    def hidden_reason(self, obj):
        """Why content that was not removed is still hidden, or ''."""
        raise NotImplementedError  # pragma: no cover

    def describe(self, obj):  # pragma: no cover - every subclass provides it
        raise NotImplementedError

    def _url(self, name, *args):
        return reverse(f'admin:{self.opts.app_label}_{self.opts.model_name}_{name}', args=args)

    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        wrap = self.admin_site.admin_view
        return [
            path('<path:object_id>/remove/', wrap(self.remove_view), name='%s_%s_remove' % info),
            path('<path:object_id>/restore/', wrap(self.restore_view), name='%s_%s_restore' % info),
        ] + super().get_urls()

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = dict(extra_context or {})
        extra_context['can_remove'] = self.has_remove_permission(request)
        extra_context['noun'] = self.noun
        if str(object_id).isdigit():
            extra_context['remove_url'] = self._url('remove', object_id)
            extra_context['restore_url'] = self._url('restore', object_id)
        return super().change_view(request, object_id, form_url, extra_context)

    def _close_reports(self, request, item, now):
        # #56: once the reported content is removed, the reports about it are
        # dealt with, so they leave the open queue (and say who dealt with
        # them). Reports that were already reviewed keep their reviewer.
        reports_admin = self.admin_site._registry[ContentReport]
        closed = 0
        for report in item.reports.filter(reviewed_at__isnull=True):
            report.reviewed_at, report.reviewed_by = now, request.user
            report.save(update_fields=['reviewed_at', 'reviewed_by'])
            reports_admin.log_change(request, report, f'Marked as reviewed (the {self.noun} was removed).')
            closed += 1
        return closed

    def _remove(self, request, items, reason):
        now = timezone.now()
        closed = 0
        for item in items:
            item.removed_at, item.removed_by, item.removal_reason = now, request.user, reason
            item.save(update_fields=['removed_at', 'removed_by', 'removal_reason'])
            self.log_change(request, item, f'Removed {self.noun}. Reason: {reason}')
            closed += self._close_reports(request, item, now)
        count = len(items)
        self.message_user(
            request,
            f'Removed 1 {self.noun}. It no longer appears in the community.' if count == 1
            else f'Removed {count} {self.noun}s. They no longer appear in the community.',
            messages.SUCCESS,
        )
        if closed:
            self.message_user(
                request, f'Marked {closed} open report{"s" if closed != 1 else ""} about {"it" if count == 1 else "them"} as reviewed.',
                messages.INFO,
            )

    def _restore(self, request, items):
        for item in items:
            item.removed_at, item.removed_by, item.removal_reason = None, None, ''
            item.save(update_fields=['removed_at', 'removed_by', 'removal_reason'])
            self.log_change(request, item, f'Restored {self.noun}.')

    def _confirm_removal(self, request, items, form_action, cancel_url, action_name=None):
        """Ask for confirmation and a reason, then remove. Returns a response to show, or None when done."""
        if request.method == 'POST' and request.POST.get('confirm') == 'yes':
            form = RemovalForm(request.POST)
            if form.is_valid():
                self._remove(request, items, form.cleaned_data['reason'])
                return None
        else:
            form = RemovalForm()
        context = {
            **self.admin_site.each_context(request),
            'title': 'Are you sure you want to remove this?',
            'opts': self.opts,
            'rows': [self.describe(item) for item in items],
            'count': len(items),
            'noun': self.noun,
            'form': form,
            'form_action': form_action,
            'cancel_url': cancel_url,
            'action_name': action_name,
            'selected': [item.pk for item in items],
            'media': self.media + form.media,
        }
        return TemplateResponse(request, 'admin/social/removal/confirmation.html', context)

    def _remove_action(self, request, queryset, action_name):
        items = list(queryset.filter(removed_at__isnull=True))
        if not items:
            self.message_user(request, f'Nothing to remove: the selected {self.noun}s are already removed.', messages.INFO)
            return None
        # The confirmation page posts back to this same list, so the action
        # runs again with confirm=yes and the reason.
        changelist = self._url('changelist')
        return self._confirm_removal(request, items, changelist, changelist, action_name=action_name)

    def _restore_action(self, request, queryset):
        items = list(queryset.filter(removed_at__isnull=False))
        self._restore(request, items)
        if items:
            self.message_user(request, f'Restored {len(items)} {self.noun}{"s" if len(items) != 1 else ""}.', messages.SUCCESS)
        else:
            self.message_user(request, f'Nothing to restore: the selected {self.noun}s are not removed.', messages.INFO)

    def _item_or_404(self, request, object_id):
        if not self.has_remove_permission(request):
            raise PermissionDenied
        item = self.get_queryset(request).filter(pk=object_id).first() if str(object_id).isdigit() else None
        if item is None:
            raise Http404
        return item

    def remove_view(self, request, object_id):
        item = self._item_or_404(request, object_id)
        change_url = self._url('change', item.pk)
        if item.is_removed:
            self.message_user(request, f'This {self.noun} is already removed.', messages.INFO)
            return HttpResponseRedirect(change_url)
        response = self._confirm_removal(request, [item], self._url('remove', item.pk), change_url)
        return response or HttpResponseRedirect(change_url)

    def restore_view(self, request, object_id):
        item = self._item_or_404(request, object_id)
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        if item.is_removed:
            self._restore(request, [item])
            self.message_user(request, f'Restored the {self.noun}. It shows in the community again.', messages.SUCCESS)
        return HttpResponseRedirect(self._url('change', item.pk))


@admin.register(FoodPost)
class FoodPostAdmin(RemovalAdminMixin, admin.ModelAdmin):
    noun = 'post'
    remove_codename = 'remove_foodpost'
    list_display = ['place_name', 'author', 'cuisine', 'rating', 'created_at', 'comments_link', 'report_count', 'status']
    list_filter = [StatusFilter, ReportedFilter, 'cuisine', 'rating', 'created_at']
    list_select_related = ['author', 'removed_by']
    search_fields = [
        'place_name', 'cuisine', 'location', 'description', 'author__email', 'author__first_name', 'author__last_name',
    ]
    date_hierarchy = 'created_at'
    ordering = ['-created_at']
    actions = ['remove_posts', 'restore_posts']
    fieldsets = (
        ('Post', {'fields': ('place_name', 'description', 'location', 'cuisine', 'rating', 'author', 'created_at')}),
        ('Moderation', {'fields': ('status', 'removed_at', 'removed_by', 'removal_reason')}),
    )
    readonly_fields = (
        'place_name', 'description', 'location', 'cuisine', 'rating', 'author', 'created_at',
        'status', 'removed_at', 'removed_by', 'removal_reason',
    )

    def describe(self, post):
        return {'title': post.place_name, 'author': post.author.email, 'text': post.description}

    @admin.display(description='Comments', ordering='_comment_count')
    def comments_link(self, post):
        # Jump to this post's comments, so a post and its discussion are
        # reviewed together.
        if not post._comment_count:
            return 0
        url = reverse('admin:social_postcomment_changelist') + f'?post__id__exact={post.pk}'
        return format_html('<a href="{}">{}</a>', url, post._comment_count)

    def visible(self):
        return FoodPost.objects.community()

    def hidden_reason(self, post):
        return '' if post.author.is_active else 'account deactivated'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('author').annotate(
            _report_count=models.Count('reports', distinct=True), _comment_count=models.Count('comments', distinct=True),
        )

    @admin.action(description='Remove selected posts', permissions=['remove'])
    def remove_posts(self, request, queryset):
        return self._remove_action(request, queryset.select_related('author'), 'remove_posts')

    @admin.action(description='Restore selected posts', permissions=['remove'])
    def restore_posts(self, request, queryset):
        return self._restore_action(request, queryset)


@admin.register(SavedPost)
class SavedPostAdmin(admin.ModelAdmin):
    list_display = ['user', 'post', 'created_at']
    list_select_related = ['user', 'post']


@admin.register(PostComment)
class PostCommentAdmin(RemovalAdminMixin, admin.ModelAdmin):
    noun = 'comment'
    remove_codename = 'remove_postcomment'
    list_display = ['short_body', 'post', 'author', 'created_at', 'report_count', 'status']
    list_filter = [StatusFilter, ReportedFilter, 'created_at']
    list_select_related = ['post__author', 'author', 'removed_by']
    search_fields = ['body', 'post__place_name', 'author__email', 'author__first_name', 'author__last_name']
    date_hierarchy = 'created_at'
    ordering = ['-created_at']
    actions = ['remove_comments', 'restore_comments']
    fieldsets = (
        ('Comment', {'fields': ('body', 'post', 'author', 'created_at')}),
        ('Moderation', {'fields': ('status', 'removed_at', 'removed_by', 'removal_reason')}),
    )
    readonly_fields = ('body', 'post', 'author', 'created_at', 'status', 'removed_at', 'removed_by', 'removal_reason')

    @admin.display(description='Comment')
    def short_body(self, comment):
        return Truncator(comment.body).chars(60)

    def describe(self, comment):
        return {
            'title': f'Comment on {comment.post.place_name}',
            'author': comment.author.email,
            'text': comment.body,
        }

    def visible(self):
        # A comment is hidden with its post, and with its own author's account.
        return PostComment.objects.community().filter(post__in=FoodPost.objects.community())

    def hidden_reason(self, comment):
        if not comment.author.is_active:
            return 'account deactivated'
        if comment.post.is_removed:
            return 'post removed'
        if not comment.post.author.is_active:
            return 'post hidden, account deactivated'
        return ''

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('author', 'post').annotate(_report_count=models.Count('reports', distinct=True))

    @admin.action(description='Remove selected comments', permissions=['remove'])
    def remove_comments(self, request, queryset):
        return self._remove_action(request, queryset.select_related('author', 'post'), 'remove_comments')

    @admin.action(description='Restore selected comments', permissions=['remove'])
    def restore_comments(self, request, queryset):
        return self._restore_action(request, queryset)


class ReportReviewFilter(admin.SimpleListFilter):
    title = 'review status'
    parameter_name = 'review'

    def lookups(self, request, model_admin):
        return [('open', 'Open'), ('reviewed', 'Reviewed')]

    def queryset(self, request, queryset):
        if self.value() == 'open':
            return queryset.filter(reviewed_at__isnull=True)
        if self.value() == 'reviewed':
            return queryset.filter(reviewed_at__isnull=False)
        return queryset


class ReportedTypeFilter(admin.SimpleListFilter):
    title = 'type'
    parameter_name = 'type'

    def lookups(self, request, model_admin):
        return [('post', 'Posts'), ('comment', 'Comments')]

    def queryset(self, request, queryset):
        if self.value() == 'post':
            return queryset.filter(post__isnull=False)
        if self.value() == 'comment':
            return queryset.filter(comment__isnull=False)
        return queryset


@admin.register(ContentReport)
class ContentReportAdmin(admin.ModelAdmin):
    # #67/#56: the reported-content queue. Open reports come first, then the
    # newest. Each report names the reported content, who wrote it, the reason
    # and details, and links to the content itself so the administrator can
    # read it in context. Marking a report reviewed (#56) records who and when
    # but never changes the content; removing content is #57. Reports cannot
    # be added, edited or deleted here.
    list_display = [
        'created_at', 'content_type_label', 'reported_content', 'content_author', 'reason', 'reporter',
        'report_count', 'review_status', 'content_status', 'view_on_site_link',
    ]
    list_filter = [ReportReviewFilter, ReportedTypeFilter, 'reason', 'created_at']
    list_select_related = ['reporter', 'reviewed_by', 'post__author', 'comment__author', 'comment__post']
    search_fields = [
        'reporter__email', 'details', 'post__place_name', 'post__description', 'comment__body',
        'post__author__email', 'comment__author__email',
    ]
    actions = ['mark_reviewed', 'mark_open']
    fieldsets = (
        ('Report', {'fields': ('content_type_label', 'reason', 'details', 'reporter', 'created_at', 'report_count')}),
        ('Reported content', {'fields': ('reported_text', 'content_author', 'content_status', 'view_on_site_link', 'moderate_link')}),
        ('Review', {'fields': ('review_status', 'reviewed_by', 'reviewed_at')}),
    )
    readonly_fields = (
        'content_type_label', 'reason', 'details', 'reporter', 'created_at', 'report_count',
        'reported_text', 'content_author', 'content_status', 'view_on_site_link', 'moderate_link',
        'review_status', 'reviewed_by', 'reviewed_at',
    )
    change_form_template = 'admin/social/contentreport/change_form.html'

    def get_queryset(self, request):
        # How many students reported the same post or comment, so repeat
        # reports stand out. Counted per join, so the two never multiply.
        return super().get_queryset(request).annotate(
            _report_count=models.Count('post__reports', distinct=True) + models.Count('comment__reports', distinct=True),
        )

    def get_ordering(self, request):
        return [models.F('reviewed_at').asc(nulls_first=True), '-created_at', '-id']

    @admin.display(description='Type')
    def content_type_label(self, report):
        return report.content_type_label

    @admin.display(description='Reported content')
    def reported_content(self, report):
        if report.post_id:
            return report.post.place_name
        return f'“{Truncator(report.comment.body).chars(80)}” on {report.comment.post.place_name}'

    @admin.display(description='Reported text')
    def reported_text(self, report):
        if report.post_id:
            post = report.post
            lines = [post.place_name, post.description]
            lines += [value for value in (post.cuisine, post.location) if value]
            return format_html_join(mark_safe('<br>'), '{}', ((line,) for line in lines))
        return format_html('{}<br><em>On the post “{}”</em>', report.comment.body, report.comment.post.place_name)

    @admin.display(description='Posted by')
    def content_author(self, report):
        return report.content.author

    @admin.display(description='Times reported', ordering='_report_count')
    def report_count(self, report):
        return getattr(report, '_report_count', None) or report.content.reports.count()

    @admin.display(description='Review', ordering='reviewed_at')
    def review_status(self, report):
        return 'Reviewed' if report.is_reviewed else 'Open'

    @admin.display(description='Content')
    def content_status(self, report):
        content = report.content
        if content.is_removed:
            return 'Removed'
        if report.comment_id and content.post.is_removed:
            return 'Hidden (post removed)'
        return 'Visible'

    @admin.display(description='Open')
    def view_on_site_link(self, report):
        post_id = report.post_id or report.comment.post_id
        return format_html('<a href="/app/community/posts/{}" target="_blank" rel="noopener">View on site</a>', post_id)

    @admin.display(description='Moderate')
    def moderate_link(self, report):
        url = reverse(f'admin:social_{self._content_model(report)}_change', args=[report.content.pk])
        return format_html('<a href="{}">Review in admin</a>', url)

    @staticmethod
    def _content_model(report):
        return 'foodpost' if report.post_id else 'postcomment'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_review_permission(self, request):
        return bool(request.user.is_active and request.user.has_perm('social.review_contentreport'))

    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        wrap = self.admin_site.admin_view
        return [
            path('<path:object_id>/review/', wrap(self.review_view), name='%s_%s_review' % info),
            path('<path:object_id>/reopen/', wrap(self.reopen_view), name='%s_%s_reopen' % info),
        ] + super().get_urls()

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = dict(extra_context or {})
        extra_context['can_review'] = self.has_review_permission(request)
        if str(object_id).isdigit():
            extra_context['review_url'] = reverse('admin:social_contentreport_review', args=[object_id])
            extra_context['reopen_url'] = reverse('admin:social_contentreport_reopen', args=[object_id])
            report = self.get_queryset(request).filter(pk=object_id).first()
            if report is not None:
                model = self._content_model(report)
                if request.user.is_active and request.user.has_perm(f'social.remove_{model}') and not report.content.is_removed:
                    extra_context['remove_content_url'] = reverse(f'admin:social_{model}_remove', args=[report.content.pk])
                    extra_context['remove_content_label'] = 'Remove this post' if report.post_id else 'Remove this comment'
        return super().change_view(request, object_id, form_url, extra_context)

    def _mark(self, request, reports, reviewed):
        for report in reports:
            if reviewed:
                report.reviewed_at, report.reviewed_by = timezone.now(), request.user
            else:
                report.reviewed_at, report.reviewed_by = None, None
            report.save(update_fields=['reviewed_at', 'reviewed_by'])
            self.log_change(request, report, 'Marked as reviewed.' if reviewed else 'Reopened.')

    @admin.action(description='Mark selected reports as reviewed', permissions=['review'])
    def mark_reviewed(self, request, queryset):
        reports = list(queryset.filter(reviewed_at__isnull=True))
        self._mark(request, reports, True)
        if reports:
            self.message_user(request, f'Marked {len(reports)} report{"s" if len(reports) != 1 else ""} as reviewed.', messages.SUCCESS)
        else:
            self.message_user(request, 'Nothing to do: the selected reports are already reviewed.', messages.INFO)

    @admin.action(description='Reopen selected reports', permissions=['review'])
    def mark_open(self, request, queryset):
        reports = list(queryset.filter(reviewed_at__isnull=False))
        self._mark(request, reports, False)
        if reports:
            self.message_user(request, f'Reopened {len(reports)} report{"s" if len(reports) != 1 else ""}.', messages.SUCCESS)
        else:
            self.message_user(request, 'Nothing to do: the selected reports are still open.', messages.INFO)

    def _report_or_404(self, request, object_id):
        if not self.has_review_permission(request):
            raise PermissionDenied
        report = self.get_queryset(request).filter(pk=object_id).first() if str(object_id).isdigit() else None
        if report is None:
            raise Http404
        return report

    def _toggle_view(self, request, object_id, reviewed):
        report = self._report_or_404(request, object_id)
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        if report.is_reviewed != reviewed:
            self._mark(request, [report], reviewed)
            self.message_user(request, 'Marked the report as reviewed.' if reviewed else 'Reopened the report.', messages.SUCCESS)
        return HttpResponseRedirect(reverse('admin:social_contentreport_change', args=[report.pk]))

    def review_view(self, request, object_id):
        return self._toggle_view(request, object_id, True)

    def reopen_view(self, request, object_id):
        return self._toggle_view(request, object_id, False)
