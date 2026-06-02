import struct
import time
from dataclasses import dataclass

from gmssl import sm3
from gmssl.sm4 import CryptSM4, SM4_DECRYPT, SM4_ENCRYPT
from pymavlink.dialects.v20 import common as mavlink2

AUTH_PROTOCOL_VERSION = 1
AUTH_ALGORITHM_SUITE = 1
AUTH_CHALLENGE_TYPE = 200
AUTH_RESPONSE_TYPE = 201
AUTH_RESULT_TYPE = 202
PROTOCOL_CHALLENGE_MAGIC = b"UL1C"
PROTOCOL_RESPONSE_MAGIC = b"UL1R"
PROTOCOL_RESULT_MAGIC = b"UL1S"
AUTH_ACCEPTED_STATUS = 1
AUTH_REJECTED_STATUS = 2
AUTH_CHALLENGE_MAGIC = b"UAVLOCK_CHAL_001"
AUTH_RESPONSE_MAGIC = b"UAVLOCK_RESP_001"
AUTH_ENCAPSULATED_DATA_SIZE = 253
_CHALLENGE_STRUCT = struct.Struct("!4sBBBB8sI32s")
_RESPONSE_STRUCT = struct.Struct("!4sBBBB8sI32s")
_RESULT_STRUCT = struct.Struct("!4sBBBB8sI")


@dataclass(frozen=True)
class AuthChallengeFrame:
    version: int
    algorithm_suite: int
    session_id: bytes
    issued_at: int
    nonce: bytes
    legacy: bool = False


@dataclass(frozen=True)
class AuthResponseFrame:
    version: int
    algorithm_suite: int
    session_id: bytes
    sent_at: int
    digest: bytes
    legacy: bool = False


@dataclass(frozen=True)
class AuthResultFrame:
    version: int
    algorithm_suite: int
    session_id: bytes
    sent_at: int
    accepted: bool


def sm3_digest(data: bytes) -> bytes:
    return bytes.fromhex(sm3.sm3_hash(list(data)))


def calc_response(nonce: bytes, password: str, session_id: bytes = b"") -> bytes:
    if session_id:
        return sm3_digest(b"UAVLOCK-V1" + session_id[:8] + nonce + password.encode("utf-8"))
    return sm3_digest(nonce + password.encode("utf-8"))


def derive_sm4_key(password: str) -> bytes:
    return sm3_digest(f"uav-control-auth:{password}".encode("utf-8"))[:16]


def sm4_encrypt(data: bytes, password: str) -> bytes:
    crypt = CryptSM4()
    crypt.set_key(derive_sm4_key(password), SM4_ENCRYPT)
    return crypt.crypt_ecb(data)


def sm4_decrypt(data: bytes, password: str) -> bytes:
    crypt = CryptSM4()
    crypt.set_key(derive_sm4_key(password), SM4_DECRYPT)
    return crypt.crypt_ecb(data)


def normalize_session_id(session_id: bytes | bytearray | None) -> bytes:
    raw = bytes(session_id or b"")
    return (raw + b"\x00" * 8)[:8]


def build_challenge_payload(nonce: bytes, password: str, session_id: bytes, issued_at: int | None = None) -> bytes:
    if len(nonce) != 32:
        raise ValueError("nonce must be 32 bytes")
    plain = _CHALLENGE_STRUCT.pack(
        PROTOCOL_CHALLENGE_MAGIC,
        AUTH_PROTOCOL_VERSION,
        AUTH_ALGORITHM_SUITE,
        0,
        0,
        normalize_session_id(session_id),
        int(time.time() if issued_at is None else issued_at),
        nonce,
    )
    return sm4_encrypt(plain, password)


def parse_challenge_payload(payload: bytes, password: str, now: int | float | None = None, max_age_seconds: int | float | None = 30) -> AuthChallengeFrame | None:
    try:
        decrypted = sm4_decrypt(payload, password)
    except Exception:
        return None
    if len(decrypted) >= _CHALLENGE_STRUCT.size and decrypted[:4] == PROTOCOL_CHALLENGE_MAGIC:
        magic, version, suite, _flags, _reserved, session_id, issued_at, nonce = _CHALLENGE_STRUCT.unpack(decrypted[: _CHALLENGE_STRUCT.size])
        if magic != PROTOCOL_CHALLENGE_MAGIC or version != AUTH_PROTOCOL_VERSION or suite != AUTH_ALGORITHM_SUITE:
            return None
        current_time = time.time() if now is None else float(now)
        if max_age_seconds is not None and abs(current_time - float(issued_at)) > float(max_age_seconds):
            return None
        return AuthChallengeFrame(version, suite, session_id, issued_at, nonce)
    if len(decrypted) >= 48 and decrypted[:16] == AUTH_CHALLENGE_MAGIC:
        return AuthChallengeFrame(0, 0, b"", 0, decrypted[16:48], legacy=True)
    return None


def build_response_payload(nonce: bytes, password: str, session_id: bytes = b"", sent_at: int | None = None) -> bytes:
    if not session_id:
        return sm4_encrypt(AUTH_RESPONSE_MAGIC + calc_response(nonce, password), password)
    digest = calc_response(nonce, password, session_id)
    plain = _RESPONSE_STRUCT.pack(
        PROTOCOL_RESPONSE_MAGIC,
        AUTH_PROTOCOL_VERSION,
        AUTH_ALGORITHM_SUITE,
        0,
        0,
        normalize_session_id(session_id),
        int(time.time() if sent_at is None else sent_at),
        digest,
    )
    return sm4_encrypt(plain, password)


def parse_response_payload(payload: bytes, password: str) -> AuthResponseFrame | None:
    try:
        decrypted = sm4_decrypt(payload, password)
    except Exception:
        return None
    if len(decrypted) >= _RESPONSE_STRUCT.size and decrypted[:4] == PROTOCOL_RESPONSE_MAGIC:
        magic, version, suite, _flags, _reserved, session_id, sent_at, digest = _RESPONSE_STRUCT.unpack(decrypted[: _RESPONSE_STRUCT.size])
        if magic != PROTOCOL_RESPONSE_MAGIC or version != AUTH_PROTOCOL_VERSION or suite != AUTH_ALGORITHM_SUITE:
            return None
        return AuthResponseFrame(version, suite, session_id, sent_at, digest)
    if len(decrypted) >= 48 and decrypted[:16] == AUTH_RESPONSE_MAGIC:
        return AuthResponseFrame(0, 0, b"", 0, decrypted[16:48], legacy=True)
    return None


def build_result_payload(session_id: bytes, accepted: bool, password: str, sent_at: int | None = None) -> bytes:
    status = AUTH_ACCEPTED_STATUS if accepted else AUTH_REJECTED_STATUS
    plain = _RESULT_STRUCT.pack(
        PROTOCOL_RESULT_MAGIC,
        AUTH_PROTOCOL_VERSION,
        AUTH_ALGORITHM_SUITE,
        status,
        0,
        normalize_session_id(session_id),
        int(time.time() if sent_at is None else sent_at),
    )
    return sm4_encrypt(plain, password)


def parse_result_payload(payload: bytes, password: str) -> AuthResultFrame | None:
    try:
        decrypted = sm4_decrypt(payload, password)
    except Exception:
        return None
    if len(decrypted) < _RESULT_STRUCT.size or decrypted[:4] != PROTOCOL_RESULT_MAGIC:
        return None
    magic, version, suite, status, _reserved, session_id, sent_at = _RESULT_STRUCT.unpack(decrypted[: _RESULT_STRUCT.size])
    if magic != PROTOCOL_RESULT_MAGIC or version != AUTH_PROTOCOL_VERSION or suite != AUTH_ALGORITHM_SUITE:
        return None
    if status not in (AUTH_ACCEPTED_STATUS, AUTH_REJECTED_STATUS):
        return None
    return AuthResultFrame(version, suite, session_id, sent_at, status == AUTH_ACCEPTED_STATUS)


def build_data64(mav: mavlink2.MAVLink, kind: int, payload: bytes) -> bytes:
    if hasattr(mavlink2, "MAVLink_data64_message"):
        clipped = payload[:64]
        data = list(clipped) + [0] * (64 - len(clipped))
        msg = mavlink2.MAVLink_data64_message(kind, len(clipped), data)
    else:
        clipped = payload[: AUTH_ENCAPSULATED_DATA_SIZE - 1]
        data = [len(clipped)] + list(clipped) + [0] * (AUTH_ENCAPSULATED_DATA_SIZE - 1 - len(clipped))
        msg = mavlink2.MAVLink_encapsulated_data_message(kind, data)
    return msg.pack(mav)


def extract_auth_payload(msg, expected_kind: int) -> tuple[bool, bytes]:
    msg_type = msg.get_type()
    if msg_type == "DATA64" and getattr(msg, "type", None) == expected_kind:
        payload_len = int(getattr(msg, "len", 0))
        return True, bytes(getattr(msg, "data", [])[:payload_len])
    if msg_type == "ENCAPSULATED_DATA" and getattr(msg, "seqnr", None) == expected_kind:
        data = list(getattr(msg, "data", []))
        if not data:
            return True, b""
        payload_len = max(0, min(int(data[0]), len(data) - 1))
        return True, bytes(data[1 : 1 + payload_len])
    return False, b""
