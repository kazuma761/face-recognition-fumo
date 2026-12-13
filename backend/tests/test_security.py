import logging

from app.security import (MaskingFilter, decrypt, encrypt, hash_password, make_token, mask_url, read_token,
                          verify_password)


def test_mask_url_hides_password():
    u = "rtsp://admin:S3cret!@10.0.0.5:554/Streaming/Channels/101"
    m = mask_url(u)
    assert "S3cret" not in m and "admin:***@10.0.0.5" in m
    assert mask_url("http://x/y?token=abc123&a=1").count("abc123") == 0
    assert mask_url("no secrets here") == "no secrets here"
    assert mask_url(None) is None


def test_log_filter_masks_records(caplog):
    log = logging.getLogger("test.mask")
    log.addFilter(MaskingFilter())
    with caplog.at_level(logging.INFO, logger="test.mask"):
        log.info("connect %s failed", "rtsp://u:topsecret@cam/1")
    assert "topsecret" not in caplog.text and "u:***@cam" in caplog.text


def test_encrypt_roundtrip_and_not_plain():
    blob = encrypt("rtsp://u:pw@h/1")
    assert b"pw@h" not in bytes(blob)
    assert decrypt(blob) == "rtsp://u:pw@h/1"
    assert decrypt(None) is None


def test_passwords_and_tokens():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h) and not verify_password("wrong", h)
    t = make_token("user-1", "viewer")
    p = read_token(t)
    assert p["sub"] == "user-1" and p["role"] == "viewer"
    assert read_token(t[:-2] + "xx") is None
