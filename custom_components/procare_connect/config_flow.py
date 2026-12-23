"""Config flow for Procare Connect."""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_CODE, CONF_EMAIL, CONF_METHOD, CONF_PASSWORD, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    LoginResult,
    ProcareAuthError,
    ProcareClient,
    ProcareError,
    ProcareMfaCodeError,
    ProcareMfaExpiredError,
    ProcareMfaRequiredError,
)
from .const import (
    CONF_BASE_URL,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MFA_AUTHENTICATOR,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)
REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)
MFA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CODE): TextSelector(TextSelectorConfig(autocomplete="one-time-code")),
    }
)


class NoKidsError(Exception):
    """The account has no children."""


class ProcareConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Procare Connect."""

    VERSION = 1

    _client: ProcareClient
    _email: str
    _password: str
    _login: LoginResult
    _mfa_method: str | None = None

    def __init__(self) -> None:
        """Start without a login in progress."""
        self._mfa_methods: list[str] = []

    async def _async_sign_in(self, step: Awaitable[LoginResult]) -> dict[str, str]:
        """Run one login step and check the account has kids. Returns the form errors.

        When the account wants a two-factor code, `_mfa_methods` is set and nothing else is.
        """
        try:
            self._login = await step
            if not await self._client.async_get_kids():
                raise NoKidsError
        except ProcareMfaRequiredError as err:
            self._mfa_methods = err.methods
        except ProcareMfaCodeError:
            return {"base": "invalid_code"}
        except ProcareMfaExpiredError:
            return {"base": "code_expired"}
        except ProcareAuthError:
            return {"base": "invalid_auth"}
        except NoKidsError:
            return {"base": "no_kids"}
        except ProcareError:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while validating the Procare login")
            return {"base": "unknown"}
        return {}

    async def _async_password_login(self, email: str, password: str) -> ConfigFlowResult:
        """Log in with a password, then finish, ask for a code or show the form again."""
        self._email = email
        self._password = password
        self._mfa_methods = []
        self._mfa_method = None
        self._client = ProcareClient(async_get_clientsession(self.hass), email, password)
        errors = await self._async_sign_in(self._client.async_login())
        if errors:
            return self._show_login_form(errors)
        if self._mfa_methods:
            return await self.async_step_mfa_method()
        return await self._async_finish()

    def _show_login_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        """Show the first form of the setup or reauth flow."""
        if self.source == SOURCE_REAUTH:
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=REAUTH_SCHEMA,
                description_placeholders={"email": self._get_reauth_entry().data[CONF_EMAIL]},
                errors=errors,
            )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_EMAIL: getattr(self, "_email", None)}
            ),
            errors=errors,
        )

    async def _async_finish(self) -> ConfigFlowResult:
        """Create the entry, or update the one being reauthenticated."""
        data = {CONF_EMAIL: self._email, CONF_PASSWORD: self._password}
        if self._mfa_method:
            # A new login would need a new code, so restarts have to reuse this one.
            data[CONF_TOKEN] = self._login.token
            data[CONF_BASE_URL] = self._login.base_url
        await self.async_set_unique_id(self._login.user_id or self._email.lower())
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=self._email, data=data)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the Procare login."""
        if user_input is None:
            return self._show_login_form({})
        return await self._async_password_login(
            user_input[CONF_EMAIL].strip(), user_input[CONF_PASSWORD]
        )

    async def async_step_mfa_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick where the two-factor code comes from. Skipped when there's only one way."""
        errors: dict[str, str] = {}
        if user_input is None and len(self._mfa_methods) == 1:
            user_input = {CONF_METHOD: self._mfa_methods[0]}
        if user_input is not None:
            self._mfa_method = user_input[CONF_METHOD]
            try:
                if self._mfa_method != MFA_AUTHENTICATOR:
                    await self._client.async_send_mfa_code(self._mfa_method)
                return await self.async_step_mfa()
            except ProcareMfaExpiredError:
                return self._show_login_form({"base": "code_expired"})
            except ProcareError:
                errors["base"] = "code_not_sent"
        return self.async_show_form(
            step_id="mfa_method",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_METHOD, default=self._mfa_methods[0]): SelectSelector(
                        SelectSelectorConfig(
                            options=self._mfa_methods, translation_key="mfa_method"
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_mfa(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the two-factor code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._mfa_method is not None
            code = "".join(user_input[CONF_CODE].split())
            errors = await self._async_sign_in(
                self._client.async_verify_mfa(self._mfa_method, code)
            )
            if not errors:
                return await self._async_finish()
            if errors["base"] != "invalid_code":
                # The code may be used up, so another try needs a new login.
                return self._show_login_form(errors)
        return self.async_show_form(step_id="mfa", data_schema=MFA_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Procare rejected the stored login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        if user_input is None:
            return self._show_login_form({})
        return await self._async_password_login(
            self._get_reauth_entry().data[CONF_EMAIL], user_input[CONF_PASSWORD]
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ProcareOptionsFlow:
        """Options: how often to poll."""
        return ProcareOptionsFlow()


class ProcareOptionsFlow(OptionsFlowWithReload):
    """Change the polling interval."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {
                    CONF_SCAN_INTERVAL: self.config_entry.options.get(
                        CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                    )
                },
            ),
        )
