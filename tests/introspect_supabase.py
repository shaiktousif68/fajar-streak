"""Check gotrue credential types used in app.py."""
import inspect
from gotrue import SyncGoTrueClient
from gotrue.types import SignUpWithEmailAndPasswordCredentials, SignInWithPasswordCredentials, User

print("SignUp fields:", SignUpWithEmailAndPasswordCredentials.__annotations__)
print("SignIn fields:", SignInWithPasswordCredentials.__annotations__)
print("User fields:", list(User.__annotations__.keys()))
print("\nrefresh_session sig:", inspect.signature(SyncGoTrueClient.refresh_session))
print("sign_out sig:", inspect.signature(SyncGoTrueClient.sign_out))
