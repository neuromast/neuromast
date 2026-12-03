"""The README's verified PicoBricks pin map and the firmware constants agree."""

from pathlib import Path

from firmware.pico.boards import (
    BRICKS_BUTTON_PIN,
    LIGHT_PIN,
    OLED_ADDRESS,
    OLED_SCL_PIN,
    OLED_SDA_PIN,
    POT_PIN,
    RELAY_PIN,
    SHTC3_ADDRESS,
    SHTC3_SCL_PIN,
    SHTC3_SDA_PIN,
    SOIL_PIN,
)

README = Path(__file__).resolve().parents[2] / "firmware" / "pico" / "README.md"


def pin_map() -> dict[str, str]:
    text = README.read_text(encoding="utf-8")
    section = text.split("## PicoBricks pin map", 1)[1].split("\n#", 1)[0]
    rows: dict[str, str] = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if line.startswith("| ") and len(cells) == 3:
            rows[cells[0]] = cells[1]
    return rows


def test_the_verified_pin_map_matches_the_firmware_constants() -> None:
    rows = pin_map()
    assert "verified on one owner board, 27 Nov, real" in README.read_text(encoding="utf-8")
    assert rows["Potentiometer"] == f"GP{POT_PIN} (ADC0)"
    assert rows["LDR"] == f"GP{LIGHT_PIN} (ADC1)"
    assert rows["Soil socket"] == f"GP{SOIL_PIN} (ADC2)"
    assert rows["Button"] == f"GP{BRICKS_BUTTON_PIN}"
    assert rows["Relay"] == f"GP{RELAY_PIN}"
    assert rows["I²C0 SDA, SCL"] == f"GP{SHTC3_SDA_PIN}, GP{SHTC3_SCL_PIN}"
    assert (OLED_SDA_PIN, OLED_SCL_PIN) == (SHTC3_SDA_PIN, SHTC3_SCL_PIN)
    assert rows["SHTC3"] == f"`{SHTC3_ADDRESS:#04x}`"
    assert rows["SSD1306 OLED"] == f"`{OLED_ADDRESS:#04x}`".replace("0x3c", "0x3C")
    assert rows["Motor driver"] == "`0x22`"
    assert (rows["Red LED"], rows["Buzzer"], rows["WS2812 RGB LED"]) == ("GP7", "GP20", "GP6")
    assert rows["IR receiver"] == "GP0"
