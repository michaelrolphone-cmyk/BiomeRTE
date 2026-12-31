"""Host-side isolation and lifecycle tests, independent of the device and Docker."""
from contextlib import ExitStack
import json
import subprocess
import unittest
from unittest.mock import patch, mock_open

import launch


class InternetTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("builtins.open", mock_open()))
        self.stack.enter_context(patch.object(launch.fcntl, "flock"))
        self.stack.enter_context(patch.object(launch, "docker", self.docker))
        self.stack.enter_context(patch.object(launch.subprocess, "run", self.run_cmd))
        self.calls = []
        self.failure_at = None
        self.stale = None

    def docker(self, *args):
        self.calls.append(args)
        if args[:2] == ("network", "ls"):
            return "old" if self.stale else ""
        if args[:2] == ("network", "inspect"):
            return json.dumps([self.stale])
        if args[:2] == ("network", "create"):
            return "net"
        if args[0] == "run":
            return "holder"
        if args[0] == "inspect":
            return "3001"
        if args[0] == "ps":
            self.assertIn("label=" + launch.LABEL, args)
            return "old-holder" if "name=^/" + launch.OWNER + "$" in args else ""
        if args[:2] == ("network", "rm") and self.failure_at == "busy":
            raise subprocess.CalledProcessError(1, args)
        return ""

    def run_cmd(self, args, **kw):
        self.calls.append(tuple(args))
        if args[-2:] == ["-f", "-"]:
            self.assertTrue(kw["check"])
            self.assertEqual(kw["input"], launch.APP_GUARD if args[0] == "nsenter" else launch.FIREWALL)
            if args[0] == self.failure_at:
                raise subprocess.CalledProcessError(1, args)

    def test_offline_default_unchanged(self):
        with launch.phone_network(False) as ns:
            cmd = launch.redroid_command(ns)
            self.assertEqual(cmd[cmd.index("--network") + 1], "none")
        self.assertFalse(self.calls)

    def test_both_guards_installed_before_boot_and_removed_after_cleanup(self):
        with launch.phone_network(True) as ns:
            self.assertEqual(ns, "holder")
            android = launch.redroid_command(ns)
            bridge = launch.command("redroid", "", "/test", ns, internet=True)
            for cmd in (android, bridge):
                self.assertEqual(cmd[cmd.index("--network") + 1], "container:holder")
                self.assertTrue({"-p", "--publish", "--publish-all"}.isdisjoint(cmd))
            self.assertIn("ROOM_INTERNET=1", bridge)
            self.assertNotIn("--privileged", bridge)
            self.assertIn("androidboot.redroid_net_dns1=1.1.1.1", android)
            self.assertEqual([a[0] for a in self.calls],
                             ["network", "network", "nft", "run", "exec", "inspect", "nsenter"])
            self.assertIn("nameserver 1.1.1.1", self.calls[4][-1])
            self.assertIn("3001", self.calls[-1])
        self.assertEqual(self.calls[-2:], [("network", "rm", "net"),
                                           ("nft", "delete", "table", "inet", launch.GUARD)])

    def test_fails_closed_without_host_or_namespace_filter(self):
        for self.failure_at in ("nft", "nsenter"):
            self.calls.clear()
            with self.assertRaises(subprocess.CalledProcessError), launch.phone_network(True):
                self.fail("unsafe phone started")
            self.assertIn(("network", "rm", "net"), self.calls)
            self.assertEqual(any(args[0] == "run" for args in self.calls), self.failure_at == "nsenter")

    def test_failed_network_cleanup_keeps_filter(self):
        self.failure_at = "busy"
        with self.assertRaises(subprocess.CalledProcessError), launch.phone_network(True):
            pass
        self.assertEqual(self.calls[-1], ("network", "rm", "net"))

    def test_only_own_stale_endpoints_are_removed(self):
        self.stale = {"Id":"old", "Options":{"com.docker.network.bridge.name":launch.BRIDGE},
                      "Labels":{}}
        with self.assertRaises(RuntimeError):
            launch.remove_stale_network()
        self.assertEqual(len(self.calls), 2)
        self.stale["Labels"] = dict([launch.LABEL.split("=")])
        launch.remove_stale_network()
        self.assertEqual(self.calls[-2:], [("rm", "-f", "old-holder"), ("network", "rm", "old")])

    def test_filter_scope(self):
        self.assertNotIn("flush ruleset", launch.FIREWALL)
        for dest in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                     "127.0.0.0/8", "100.64.0.0/10", "168.63.129.16"):
            self.assertIn(dest, launch.FIREWALL)
        self.assertEqual(launch.FIREWALL.count("meta nfproto != ipv4 counter drop"), 2)
        self.assertIn('oifname "'+launch.BRIDGE+'" ct state established,related return', launch.FIREWALL)
        for port in ("5037", "5555", "18765"):
            self.assertIn(port, launch.APP_GUARD)
        self.assertNotIn(" 8765", launch.APP_GUARD)
