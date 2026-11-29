"""Local auth flags. Passwords never leave the server."""

import logging

from backend.config import settings

logger = logging.getLogger("vanta.auth")


def bootstrap_configured() -> bool:
    return bool(
        settings.BOOTSTRAP_OFFICER_USERNAME.strip()
        and settings.BOOTSTRAP_OFFICER_PASSWORD.get_secret_value().strip()
    )


def dev_bypass_enabled() -> bool:
    """Unsigned officer access. Only AUTH_DEV_BYPASS=true turns this on."""
    return bool(settings.AUTH_DEV_BYPASS)


def auth_required() -> bool:
    # AUTH_REQUIRED=false is not a bypass. Unsigned access is AUTH_DEV_BYPASS only.
    return not dev_bypass_enabled()


def cookie_secure() -> bool:
    # Local Vite over http needs Secure=false. Turn on behind HTTPS.
    return bool(settings.AUTH_COOKIE_SECURE)


def missing_bootstrap_message() -> str:
    return (
        "Officer sign-in is required, but BOOTSTRAP_OFFICER_USERNAME and "
        "BOOTSTRAP_OFFICER_PASSWORD are not set. Add both to the .env file in the "
        "project root (copy .env.example), then restart the API. Example: "
        "BOOTSTRAP_OFFICER_USERNAME=watch.officer and "
        "BOOTSTRAP_OFFICER_PASSWORD=choose-a-private-password."
    )


def public_auth_config() -> dict:
    required = auth_required()
    ready = bootstrap_configured()
    bypass = dev_bypass_enabled()
    if bypass:
        note = (
            "AUTH_DEV_BYPASS is on. Unsigned API calls share the local-dev officer. "
            "The control room still asks officers to sign in."
        )
    elif required and not ready:
        note = missing_bootstrap_message()
    else:
        note = "Sign in with the bootstrap officer account from .env. Citizen field reports use their own signup."
    return {
        "provider": "local",
        "required": required,
        "dev_bypass": bypass,
        "bootstrap_ready": ready,
        "setup_error": missing_bootstrap_message() if required and not ready else None,
        "citizen_signup": True,
        "note": note,
    }


def log_auth_posture() -> None:
    """Startup log. Bypass is loud; a missing bootstrap account is an error, not a silent open door."""
    if dev_bypass_enabled():
        logger.warning(
            "AUTH_DEV_BYPASS=true — officer endpoints accept unsigned requests as the shared "
            "local-dev officer (id local-dev). This is off by default. Do not enable it on a "
            "shared or deployed machine. Set AUTH_DEV_BYPASS=false to require sign-in."
        )
        return
    if not settings.AUTH_REQUIRED:
        logger.warning(
            "AUTH_REQUIRED=false is ignored. Officer sign-in stays required. "
            "Set AUTH_DEV_BYPASS=true only to opt in to unsigned local API access."
        )
    if not bootstrap_configured():
        logger.error(missing_bootstrap_message())
    else:
        logger.info(
            "Officer sign-in is required. Bootstrap username is %s.",
            settings.BOOTSTRAP_OFFICER_USERNAME.strip(),
        )
