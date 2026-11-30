"""Text validation shared by student-authored coursework and community forms."""
import unicodedata

from django import forms


def visible_text(value):
    # Keep meaningful joiners/combining marks inside real text; only reject
    # values with no visible base character (e.g. entirely zero-width spaces).
    if value and not any(not char.isspace() and unicodedata.category(char)[0] not in 'CZM' for char in value):
        raise forms.ValidationError('Enter text containing at least one visible character.')


class VisibleTextMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if field.required and isinstance(field, forms.CharField):
                field.validators.append(visible_text)
