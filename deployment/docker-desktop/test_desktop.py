"""Offline deployment contract checks: python3 -m unittest discover -s deployment/docker-desktop."""

import importlib.util
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("desktop_k8s", ROOT / "hack/desktop-k8s.py")
desktop = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(desktop)


class DeploymentContractTest(unittest.TestCase):
    def test_all_current_maven_services_have_local_images(self):
        pom = ET.parse(ROOT / "pom.xml")
        modules = {node.text for node in pom.findall("{*}modules/{*}module")}
        expected = modules - {"ts-common"}
        actual = {desktop.app_name(name) for name in desktop.CATALOG["java"]}
        self.assertEqual(expected, actual)
        self.assertEqual(46, len(desktop.services()))

    def test_render_is_offline_and_all_application_images_are_local(self):
        with patch.object(desktop.subprocess, "run", side_effect=AssertionError("Not offline")):
            rendered = json.loads(desktop.manifest(desktop.infrastructure() + desktop.applications("test")))
        items = rendered["items"]
        deployments = [item for item in items if item["kind"] == "Deployment"]
        self.assertEqual(49, len(deployments))
        for item in deployments:
            self.assertEqual("train-ticket-local", item["metadata"]["namespace"])
            if item["metadata"]["name"].startswith("ts-"):
                container = item["spec"]["template"]["spec"]["containers"][0]
                self.assertEqual("Never", container["imagePullPolicy"])
                self.assertTrue(container["image"].startswith("train-ticket-local/"))
                self.assertTrue(container["image"].endswith(":test"))

    def test_java_ports_match_current_application_configuration(self):
        for short, port in desktop.CATALOG["java"].items():
            base = ROOT / desktop.app_name(short) / "src/main/resources"
            config = base / "application.yml"
            if not config.exists():
                config = base / "application.yaml"
            match = re.search(r"(?m)^server:\s*\n\s+port:\s*(\d+)", config.read_text())
            self.assertIsNotNone(match, short)
            self.assertEqual(port, int(match.group(1)), short)

    def test_database_configuration_matches_created_schemas(self):
        sql = next(item for item in desktop.infrastructure()
                   if item["kind"] == "ConfigMap")["data"]["01-databases.sql"]
        apps = {item["metadata"]["name"]: item for item in desktop.applications("test")
                if item["kind"] == "Deployment"}
        schemas = set()
        for short in desktop.CATALOG["databases"]:
            container = apps[desktop.app_name(short)]["spec"]["template"]["spec"]["containers"][0]
            values = {item["name"]: item["value"] for item in container["env"]}
            prefix = short.upper().replace("-", "_") + "_MYSQL_"
            schema = values[prefix + "DATABASE"]
            self.assertNotIn(schema, schemas)
            schemas.add(schema)
            self.assertIn("CREATE DATABASE IF NOT EXISTS `{}`".format(schema), sql)
            self.assertEqual("mysql", values[prefix + "HOST"])

    def test_all_generated_service_targets_exist(self):
        items = desktop.infrastructure() + desktop.applications("test")
        deployments = {item["metadata"]["name"]: item for item in items if item["kind"] == "Deployment"}
        for item in items:
            if item["kind"] == "Service":
                name = item["spec"]["selector"]["app"]
                containers = deployments[name]["spec"]["template"]["spec"]["containers"]
                actual_ports = {p["containerPort"] for c in containers for p in c["ports"]}
                self.assertTrue({p["targetPort"] for p in item["spec"]["ports"]} <= actual_ports)


if __name__ == "__main__":
    unittest.main()
