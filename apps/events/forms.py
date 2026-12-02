from django import forms


class InviteFriendForm(forms.Form):
    # #25: who to invite to an event, plus an optional note. The view checks
    # that the student is actually a friend.
    friend_id = forms.IntegerField(
        min_value=1,
        error_messages={
            'required': 'Choose a friend to invite.',
            'invalid': 'Choose a friend to invite.',
            'min_value': 'Choose a friend to invite.',
        },
    )
    note = forms.CharField(
        required=False,
        max_length=2000,
        strip=True,
        error_messages={'max_length': 'Notes must be 2000 characters or fewer.'},
    )
