from datetime import datetime

from django import forms
from django.utils import timezone
from .models import Course, Assignment, Exam
from apps.validation import VisibleTextMixin


class CourseForm(VisibleTextMixin, forms.ModelForm):
    semester = forms.ChoiceField(
        error_messages={'required': 'Semester is required.'},
    )

    class Meta:
        model = Course
        fields = ['name', 'code', 'semester']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        terms = ('Spring', 'Summer', 'Fall')
        term_index = 0 if today.month <= 5 else 1 if today.month <= 8 else 2
        current = today.year * len(terms) + term_index
        self.fields['semester'].choices = [
            (
                f'{terms[index]} {year}',
                f'{terms[index]} {year}' + (' (current)' if (year, index) == (today.year, term_index) else ''),
            )
            for year, index in (divmod(current + offset, len(terms)) for offset in (-1, 0, 1))
        ]
        # Keep an edited course's semester selectable after it ages out of the window.
        saved = self.instance.semester if self.instance.pk else ''
        if saved and saved not in dict(self.fields['semester'].choices):
            self.fields['semester'].choices.insert(0, (saved, saved))
        self.initial.setdefault('semester', f'{terms[term_index]} {today.year}')
        self.fields['name'].required = True
        self.fields['semester'].required = True
        self.fields['code'].required = False
        self.fields['name'].error_messages['required'] = 'Course name is required.'
        self.fields['semester'].error_messages['required'] = 'Semester is required.'


class DeadlineField(forms.DateTimeField):
    original = None
    default_error_messages = {
        'ambiguous_timezone': 'This time occurs twice or does not exist because the clocks change in New York. Choose a different time.',
    }

    def validate(self, value):
        super().validate(value)
        if value and not 1900 <= value.year <= 2100:
            raise forms.ValidationError('Choose a date between 1900 and 2100.')

    def to_python(self, value):
        if value is None:
            return None
        if not isinstance(value, str):
            raise forms.ValidationError(self.error_messages['invalid'], code='invalid')
        if self.original and value == timezone.localtime(self.original).strftime('%Y-%m-%dT%H:%M'):
            return self.original
        # Django also accepts ISO date-only input; require an explicit time.
        if value.strip():
            try:
                datetime.strptime(value, '%Y-%m-%dT%H:%M')
            except ValueError:
                raise forms.ValidationError(self.error_messages['invalid'], code='invalid')
        try:
            return super().to_python(value)
        except forms.ValidationError as exc:
            if exc.code == 'ambiguous_timezone':
                raise forms.ValidationError(self.error_messages['ambiguous_timezone'], code='ambiguous_timezone') from exc
            raise


class AssignmentForm(VisibleTextMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['due_date'].original = self.instance.due_date

    due_date = DeadlineField(
        label='Deadline',
        input_formats=['%Y-%m-%dT%H:%M'],
        error_messages={
            'required': 'A deadline date and time are required.',
            'invalid': 'Enter a valid deadline date and time.',
        },
    )

    class Meta:
        model = Assignment
        fields = ['title', 'due_date', 'description', 'priority', 'estimated_workload']


class ExamForm(VisibleTextMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['starts_at'].original = self.instance.starts_at

    starts_at = DeadlineField(
        label='Date and time',
        input_formats=['%Y-%m-%dT%H:%M'],
        error_messages={
            'required': 'An exam date and time are required.',
            'invalid': 'Enter a valid exam date and time.',
        },
    )

    class Meta:
        model = Exam
        fields = ['title', 'starts_at', 'location', 'priority', 'estimated_workload']
        error_messages = {
            'title': {'required': 'Exam title is required.'},
        }
