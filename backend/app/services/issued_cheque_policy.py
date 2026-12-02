"""Cheque-specific finance classifications, shared by issued-cheque reports."""

# Confirmed as guarantees by finance on 2026-12-02 from the 13-row review list.
# Scope is source + primary key, so other cheques to the same payee stay ordinary.
CONFIRMED_GUARANTEE_CHEQUE_IDS = frozenset({
    "rahkaran:7465", "rahkaran:7464", "rahkaran:7466", "rahkaran:6753",
    "rahkaran:8266", "rahkaran:8418", "rahkaran:7187", "rahkaran:8250",
    "rahkaran:8312", "rahkaran:2425", "rahkaran:535", "rahkaran:211", "rahkaran:144",
})


def is_confirmed_guarantee(system: str, cheque_id: object) -> bool:
    return f"{system}:{cheque_id}" in CONFIRMED_GUARANTEE_CHEQUE_IDS
