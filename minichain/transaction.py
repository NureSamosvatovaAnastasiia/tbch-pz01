from dataclasses import dataclass
from typing import Optional

from .crypto import (
    Wallet,
    address_from_public_key,
    canonical_json,
    is_address,
    is_hex,
    sha256_hex,
    verify_signature,
)

COINBASE_SENDER = "0" * 40       
TX_DOMAIN = b"minichain-tx-v1|" 
MAX_AMOUNT = 2 ** 63

_FIELDS = ("sender", "recipient", "amount", "fee", "nonce", "public_key", "signature")


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


@dataclass
class Transaction:
    sender: str         
    recipient: str      
    amount: int        
    fee: int           
    nonce: int          
    public_key: str = "" 
    signature: str = ""   
    
    def signing_bytes(self) -> bytes:
        body = {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": self.amount,
            "fee": self.fee,
            "nonce": self.nonce,
        }
        return TX_DOMAIN + canonical_json(body)

    def to_dict(self) -> dict:
        return {f: getattr(self, f) for f in _FIELDS}

    def canonical_bytes(self) -> bytes:
        return canonical_json(self.to_dict())

    @property
    def txid(self) -> str:
        return sha256_hex(self.canonical_bytes())

    @property
    def size(self) -> int:
        return len(self.canonical_bytes())

    @property
    def is_coinbase(self) -> bool:
        return self.sender == COINBASE_SENDER

    @classmethod
    def create_signed(cls, wallet: Wallet, recipient: str, amount: int, fee: int, nonce: int) -> "Transaction":
        tx = cls(wallet.address, recipient, amount, fee, nonce, wallet.public_hex, "")
        tx.signature = wallet.sign(tx.signing_bytes())
        return tx

    @classmethod
    def coinbase(cls, recipient: str, amount: int, block_index: int) -> "Transaction":
        """Винагорода майнеру. nonce = номер блоку, щоб txid різних coinbase не збігалися."""
        return cls(COINBASE_SENDER, recipient, amount, 0, block_index, "", "")

    @classmethod
    def from_dict(cls, d) -> "Transaction":
        """Розбір недовірених даних: перевіряє лише форму; семантику перевіряє check_format."""
        if not isinstance(d, dict) or set(d.keys()) != set(_FIELDS):
            raise ValueError("transaction must be an object with fields " + ", ".join(_FIELDS))
        for f in ("sender", "recipient", "public_key", "signature"):
            if not isinstance(d[f], str):
                raise ValueError(f"field {f} must be a string")
        for f in ("amount", "fee", "nonce"):
            if not _is_int(d[f]):
                raise ValueError(f"field {f} must be an integer")
        return cls(**{f: d[f] for f in _FIELDS})

    def check_format(self) -> Optional[str]:
        if not is_address(self.sender) or not is_address(self.recipient):
            return "sender/recipient must be 40-char lowercase hex addresses"
        if not (0 <= self.amount <= MAX_AMOUNT and 0 <= self.fee <= MAX_AMOUNT and 0 <= self.nonce <= MAX_AMOUNT):
            return "amount, fee and nonce must be in range 0..2^63"
        if self.is_coinbase:
            if self.fee != 0 or self.public_key or self.signature:
                return "coinbase must have zero fee and no key/signature"
            return None
        if self.amount <= 0:
            return "amount must be positive"
        if not is_hex(self.public_key, 64):
            return "public_key must be 64 hex chars"
        if not is_hex(self.signature, 128):
            return "signature must be 128 hex chars"
        return None

    def check_signature(self) -> Optional[str]:
        if address_from_public_key(self.public_key) != self.sender:
            return "public key does not match sender address"
        if not verify_signature(self.public_key, self.signing_bytes(), self.signature):
            return "invalid signature"
        return None
