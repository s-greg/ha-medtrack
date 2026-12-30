"""Changing an entity ID in Home Assistant (Settings > Entities > rename)."""

from __future__ import annotations

from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity

from custom_components.medtrack.entity import MedTrackEntity

from .conftest import local, move_to, press, start_hub

# Home Assistant 2026.11+ changes entity IDs in place for entities that opt in.
IN_PLACE = hasattr(Entity, "async_entity_id_changed")


async def test_renamed_entities_keep_working(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Renamed medication and hub entities keep working; from 2026.11 the
    change is made in place (not removed and added again)."""
    await start_hub(hass, freezer)
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    registry = er.async_get(hass)
    added = 0
    original = MedTrackEntity.async_added_to_hass

    async def counting(self: MedTrackEntity) -> None:
        nonlocal added
        added += 1
        await original(self)

    with patch.object(MedTrackEntity, "async_added_to_hass", counting):
        for old, new in (
            ("sensor.metformin_status", "sensor.morning_pill_status"),
            ("button.metformin_take", "button.morning_pill_take"),
            ("sensor.medtrack_doses_taken_today", "sensor.pills_taken_today"),
        ):
            registry.async_update_entity(old, new_entity_id=new)
        await hass.async_block_till_done()

    assert hass.states.get("sensor.metformin_status") is None
    assert hass.states.get("sensor.morning_pill_status").state == "pending"
    if IN_PLACE:
        assert added == 0

    await press(hass, "button.morning_pill_take")
    assert hass.states.get("sensor.morning_pill_status").state == "taken"
    assert hass.states.get("sensor.metformin_stock").state == "28.0"
    assert hass.states.get("sensor.pills_taken_today").state == "1"
