from django.contrib.auth import password_validation


class UserAttributeSimilarityValidator(password_validation.UserAttributeSimilarityValidator):
    def get_help_text(self):
        return "アカウント情報と似すぎているパスワードは使えません。"

    def get_error_message(self):
        return "アカウント情報と似すぎています。別のパスワードを入力してください。"


class MinimumLengthValidator(password_validation.MinimumLengthValidator):
    def get_help_text(self):
        return f"{self.min_length}文字以上で入力してください。"

    def get_error_message(self):
        return f"パスワードが短すぎます。{self.min_length}文字以上で入力してください。"


class CommonPasswordValidator(password_validation.CommonPasswordValidator):
    def get_help_text(self):
        return "よく使われるパスワードは使えません。"

    def get_error_message(self):
        return "このパスワードはよく使われています。別のパスワードを入力してください。"


class NumericPasswordValidator(password_validation.NumericPasswordValidator):
    def get_help_text(self):
        return "数字だけのパスワードは使えません。"

    def get_error_message(self):
        return "パスワードに数字以外の文字を含めてください。"
