"""In a container a preview's server listens on every interface, or the preview gateway, in
another container, cannot reach it: the loopback host is replaced wherever a stack's command
names it."""

from __future__ import annotations

import pytest

from aifp.adapters.base import TechnologyAdapter
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.laravel import LaravelAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.preview.service import bind_to

ANY = "0.0.0.0"  # what a server in a sandbox listens on


@pytest.mark.parametrize("adapter", [FastAPIAdapter(), LaravelAdapter(), ReactViteAdapter()])
def test_every_stack_listens_on_the_host_it_is_given(adapter: TechnologyAdapter) -> None:
    argv = adapter.dev_cmd(8123)
    bound = bind_to(argv, ANY)
    assert not any("127.0.0.1" in arg for arg in bound), bound
    assert any(ANY in arg for arg in bound), bound
    assert bind_to(argv, "127.0.0.1") == argv  # on the host nothing changes


def test_the_host_alone_with_its_port_or_in_a_url() -> None:
    assert bind_to(["--host", "127.0.0.1"], ANY) == ["--host", ANY]
    assert bind_to(["php", "-S", "127.0.0.1:8000"], ANY) == ["php", "-S", f"{ANY}:8000"]
    assert bind_to(["--urls", "http://127.0.0.1:5000"], ANY) == ["--urls", f"http://{ANY}:5000"]
    assert bind_to(["--host=127.0.0.1"], ANY) == [f"--host={ANY}"]


def test_other_addresses_and_names_are_left_alone() -> None:
    kept = ["127.0.0.10", "10.127.0.0.1", "127.0.0.1.nip.io", "x127.0.0.1", "localhost"]
    assert bind_to(kept, ANY) == kept
