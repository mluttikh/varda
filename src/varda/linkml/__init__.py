"""LinkML in: turning a LinkML model of an earlier varda into table files.

Everything varda knows about LinkML is in this package, and nothing outside
it imports it but ``varda convert``. It needs LinkML's own reader, which the
rest of varda does not, so that is an extra to install::

    pip install "varda[linkml]"

:mod:`~varda.linkml.settings` reads the ``varda.toml`` beside the model,
:mod:`~varda.linkml.read` builds a :class:`~varda.snapshot.Model` from the
schema, and :mod:`~varda.linkml.write` writes that as table files.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

__all__ = ["LinkmlMissingError", "convert"]


class LinkmlMissingError(Exception):
    """LinkML's reader is not installed, and only this needs it."""


def convert(path: str | pathlib.Path) -> tuple[dict[str, str], list[str]]:
    """Write a LinkML model as table files.

    Returns each file's text by its path in the new project, and a line for
    everything that was changed, copied or left behind.
    """
    try:
        import linkml_runtime  # noqa: PLC0415 — an extra
    except ImportError as exc:
        msg = (
            "reading a LinkML model takes LinkML's own reader; install it "
            'with  pip install "varda[linkml]"'
        )
        raise LinkmlMissingError(msg) from exc
    from . import write  # noqa: PLC0415 — needs the extra
    from .settings import Settings  # noqa: PLC0415 — needs the extra

    settings = Settings.near(path)
    return write.convert(settings.model(path), settings)
