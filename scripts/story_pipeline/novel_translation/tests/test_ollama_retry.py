"""Tests for Ollama HTTP retry helper."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

ROOT = Path(__file__).resolve().parents[4]
SCRIPT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from ollama_context import ollama_chat_with_retry


def test_ollama_chat_retries_then_succeeds():
    ok = MagicMock()
    ok.raise_for_status = MagicMock()
    ok.json = MagicMock(return_value={"message": {"content": "ok"}})
    fail = requests.HTTPError("500")
    fail.response = MagicMock(status_code=500)

    with patch("requests.post", side_effect=[fail, ok]) as post:
        with patch("time.sleep"):
            resp = ollama_chat_with_retry(
                "http://127.0.0.1:11434/api/chat",
                {"model": "x"},
                timeout=1,
                retries=3,
                backoff_s=0.01,
                label="test",
            )
    assert resp is ok
    assert post.call_count == 2


def test_ollama_chat_raises_after_retries_exhausted():
    err = requests.ConnectionError("down")
    with patch("requests.post", side_effect=err):
        with patch("time.sleep"):
            with pytest.raises(requests.ConnectionError):
                ollama_chat_with_retry(
                    "http://127.0.0.1:11434/api/chat",
                    {"model": "x"},
                    timeout=1,
                    retries=2,
                    backoff_s=0.01,
                )
