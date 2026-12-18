import unittest
from unittest.mock import patch

from catalog_lib import signing
from catalog_lib.snapshot import verify_snapshot


class _MemoryInput:
    """Only simulated presence and ordinary bytes: no files, roots, or cryptography."""

    def __init__(self, has_root: bool, name: str = "") -> None:
        self.has_root = has_root
        self.name = name

    def __truediv__(self, name: str) -> "_MemoryInput":
        return _MemoryInput(self.has_root, name)

    def __str__(self) -> str:
        return self.name

    def is_file(self) -> bool:
        return (self.name in {"catalog.json", "catalog.json.sig"}
                or self.has_root and self.name == "keys/plugin_trust.pub.pem")

    def read_bytes(self) -> bytes:
        return {
            "catalog.json": b"ordinary synthetic input",
            "catalog.json.sig": b"non-signature fixture marker",
        }[self.name]


class TestSnapshotTrustDiagnostics(unittest.TestCase):
    def test_missing_root_and_unaccepted_signature_both_refuse_with_distinct_reasons(self):
        with patch.object(signing, "_verify_signature", return_value=False) as verify_signature:
            missing_ok, missing = verify_snapshot(_MemoryInput(False))
            self.assertFalse(missing_ok)
            verify_signature.assert_not_called()
            invalid_ok, invalid = verify_snapshot(_MemoryInput(True))
            self.assertFalse(invalid_ok)
            verify_signature.assert_called_once()
        self.assertEqual(missing, ["快照未配置受信公钥，无法复核目录签名（拒绝离线使用）"])
        self.assertEqual(invalid, ["快照 catalog.json.sig 未覆盖当前 catalog.json（签名无效，拒绝离线使用）"])
