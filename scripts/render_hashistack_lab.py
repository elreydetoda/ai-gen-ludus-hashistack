#!/usr/bin/env python3
"""Render the HashiStack Ludus config with fixture toggle overrides."""

from __future__ import annotations

import argparse

from apply_ludus_hashistack_lab import (
    add_fixture_options,
    render_config,
    resolve_fixture_overrides,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_fixture_options(parser)
    args = parser.parse_args()
    try:
        rendered = render_config(resolve_fixture_overrides(args))
    except ValueError as exc:
        parser.error(str(exc))
    print(rendered.decode("utf-8"), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
