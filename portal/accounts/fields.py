from django import forms


class RecipientField(forms.ModelChoiceField):
    def label_from_instance(self, member):
        return f"{member.display_name}（{member.login_id}）" if member.login_id else member.display_name
