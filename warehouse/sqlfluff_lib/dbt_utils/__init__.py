"""Lint-time stand-ins for dbt_utils macros (used only by sqlfluff's jinja templater, never by dbt)."""


def generate_surrogate_key(field_list):
    return "to_hex(md5(concat(" + ", '-', ".join(f"cast({f} as string)" for f in field_list) + ")))"


def star(from_relation=None, except_=None, **_):
    return "*"
