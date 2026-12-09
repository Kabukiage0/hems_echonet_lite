
"""On-demand property read actions for ECHONET Lite."""

import re
from typing import cast

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)

from .const import DOMAIN
from .runtime import EchonetLiteConfigEntry


SERVICE_GET_PROPERTIES = "get_properties"
GET_REQUEST_TIMEOUT = 5.0


def _validate_epc(value: str) -> int:
    """Validate and convert a hexadecimal EPC."""
    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{2}", value):
        raise vol.Invalid(f"Invalid EPC: {value}")

    epc = int(value, 16)

    if not 0x80 <= epc <= 0xFF:
        raise vol.Invalid(f"EPC out of range: {value}")

    return epc


GET_PROPERTIES_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("epcs"): vol.All(
            [vol.All(str, _validate_epc)],
            vol.Length(min=1, max=16),
        ),
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register ECHONET Lite actions."""

    async def handle_get_properties(
        call: ServiceCall,
    ) -> ServiceResponse:
        """Read properties directly from an ECHONET Lite device."""

        entity_id = call.data["entity_id"]
        epcs = call.data["epcs"]

        if len(epcs) != len(set(epcs)):
            raise ServiceValidationError(
                "Duplicate EPCs are not allowed"
            )

        entity = er.async_get(hass).async_get(entity_id)

        if (
            entity is None
            or entity.platform != DOMAIN
            or entity.device_id is None
            or entity.config_entry_id is None
        ):
            raise ServiceValidationError(
                f"Not an ECHONET Lite entity: {entity_id}"
            )

        entry = hass.config_entries.async_get_entry(
            entity.config_entry_id
        )

        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
        ):
            raise HomeAssistantError(
                "ECHONET Lite integration is not loaded"
            )

        controller = cast(
            EchonetLiteConfigEntry, entry
        ).runtime_data

        manager = controller.coordinator.device_manager

        device = dr.async_get(hass).async_get(entity.device_id)

        if device is None:
            raise ServiceValidationError(
                f"Device not found: {entity_id}"
            )

        device_keys = {
            key
            for domain, key in device.identifiers
            if domain == DOMAIN and key in manager.data
        }

        if len(device_keys) != 1:
            raise HomeAssistantError(
                f"Cannot identify ECHONET Lite device: {entity_id}"
            )

        device_key = next(iter(device_keys))
        node = manager.data[device_key]

        unsupported = set(epcs) - node.get_epcs

        if unsupported:
            values = ", ".join(
                f"{epc:02X}" for epc in sorted(unsupported)
            )
            raise ServiceValidationError(
                f"GET is not supported for EPCs: {values}"
            )

        response = await manager.poll_device(
            device_key,
            epcs,
            request_timeout=GET_REQUEST_TIMEOUT,
        )

        if response is None:
            raise HomeAssistantError(
                f"No GET response from {entity_id}"
            )

        if response.esv.name != "GET_RES":
            raise HomeAssistantError(
                f"GET failed: {response.esv.name}"
            )

        received: dict[int, bytes] = {}

        for prop in response.properties:
            if prop.epc in received or not prop.edt:
                raise HomeAssistantError(
                    f"Invalid response for EPC {prop.epc:02X}"
                )

            received[prop.epc] = prop.edt

        if set(received) != set(epcs):
            raise HomeAssistantError(
                "GET response EPCs do not match requested EPCs"
            )

        return {
            "properties": {
                f"{epc:02X}": received[epc].hex().upper()
                for epc in epcs
            },
            "latency": response.latency,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_PROPERTIES,
        handle_get_properties,
        schema=GET_PROPERTIES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
