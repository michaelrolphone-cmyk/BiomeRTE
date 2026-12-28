"""Failures rejected before any per-step call to a rented host."""
import pathlib
import tempfile
import unittest
from unittest.mock import Mock, patch

from textile_session import RemoteChannel, SessionUnavailable
from textile_session_service import TextileSessions


class BatchFence(unittest.TestCase):
    def test_stale_renderer_does_not_open_host(self):
        with tempfile.TemporaryDirectory() as d:
            service = TextileSessions(d, pathlib.Path(__file__).parents[1])
            with patch.object(service, "_placement", side_effect=AssertionError):
                for kind, rows in (("step", []), ("batch", []), ("batch", [{}]),
                                   ("batch", None), ("batch", [{}, {}])):
                    reply = service._call(dict(kind=kind, session="a", asset={}, inputs=rows,
                                               previousHash="foreign"), lambda q: True)
                    self.assertEqual(reply["mode"], "local")
            service.close()

    def test_legacy_transport_cannot_send_individual_steps(self):
        ch = RemoteChannel.__new__(RemoteChannel)
        for kind in ("propose", "commit"):
            with self.assertRaisesRegex(SessionUnavailable, "coherent remote batch"):
                ch.call(dict(kind=kind))

    def test_continuation_must_bind_both_prior_state_and_body(self):
        for prior, body in ((None, "b"), ("q", "b"), ("s", "old")):
            with tempfile.TemporaryDirectory() as d:
                service = TextileSessions(d, pathlib.Path(__file__).parents[1])
                remote = Mock(state_hash="s", body_frame="b")
                service.session, service.key = remote, "a"
                reply = service._call(dict(kind="batch", session="a", inputs=[{}, {}],
                                           previousHash=prior, previousBodyFrame=body), lambda q: True)
                self.assertEqual(reply["mode"], "local")
                remote.advance_batch.assert_not_called()
                remote.close.assert_called_once()
