from src.kx.campaign_ga4 import row_to_kx_payload


def test_row_to_kx_payload_maps_channel_fields_only():
    row = {
        "date": "2026-11-30",
        "utm_source": "google",
        "source": "google",
        "gmv": "12.50",
        "sessions": "3",
    }
    payload = row_to_kx_payload(row, property_id="352673114")
    assert payload == {
        "property_id": "352673114",
        "date": "2026-11-30",
        "utm_source": "google",
        "utm_medium": "",
        "utm_campaign": "",
        "utm_content": "",
        "device_type": "",
        "device_os": "",
        "source": "google",
        "gmv": "12.50",
        "sessions": "3",
    }
