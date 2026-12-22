"""The passkey (WebAuthn) checks, done by the webauthn package. User verification is always
required: a fingerprint, a face or the device's PIN, not just a touch."""

import hashlib
import json

from webauthn import (base64url_to_bytes, generate_authentication_options, generate_registration_options,
                      options_to_json, verify_authentication_response, verify_registration_response)
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)

_REQUIRED = UserVerificationRequirement.REQUIRED


def _known(keys: list[dict]) -> list[PublicKeyCredentialDescriptor]:
    return [PublicKeyCredentialDescriptor(id=base64url_to_bytes(k["credential_id"])) for k in keys]


def register_options(rp_id: str, user: str, challenge: bytes, keys: list[dict]) -> dict:
    return json.loads(options_to_json(generate_registration_options(
        rp_id=rp_id, rp_name="Agent Command Center", user_name=user,
        user_id=hashlib.sha256(user.encode()).digest(), challenge=challenge, exclude_credentials=_known(keys),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED, user_verification=_REQUIRED))))


def registered(credential: dict, challenge: bytes, rp_id: str, origin: str) -> dict:
    done = verify_registration_response(
        credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
        expected_origin=origin, require_user_verification=True)
    return {"id": bytes_to_base64url(done.credential_id), "public_key": done.credential_public_key,
            "sign_count": done.sign_count}


def verify_options(rp_id: str, challenge: bytes, keys: list[dict]) -> dict:
    return json.loads(options_to_json(generate_authentication_options(
        rp_id=rp_id, challenge=challenge, allow_credentials=_known(keys), user_verification=_REQUIRED)))


def verified(credential: dict, challenge: bytes, rp_id: str, origin: str, known: dict) -> int:
    """The new use counter, or an exception. A counter that goes back means a copied passkey."""
    return verify_authentication_response(
        credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
        credential_public_key=known["public_key"], credential_current_sign_count=known["sign_count"],
        require_user_verification=True).new_sign_count
