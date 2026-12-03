"""The public source repository must not regain a competing GHCR publisher.

This checks the executable workflow configuration, including a renamed or new
workflow. Fixtures cover both GITHUB_TOKEN permission grants and explicit
publication using other credentials. It is a source-policy regression check,
not a claim about live GitHub repository or package settings.
"""
import re
from pathlib import Path
import unittest


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
TARGETS = ("biomerte-service-runner", "biomerte-service-authority",
           "biomerte-portable-services")


def publication_violations(workflow):
    # Ignore explanatory comments; join shell continuation lines so splitting a
    # release command across YAML block-scalar lines does not hide it.
    executable = re.sub(r"(?m)^\s*#.*$", "", workflow)
    executable = re.sub(r"\\\r?\n\s*", " ", executable)
    violations = []
    if re.search(r"\bpackages['\"]?\s*:\s*['\"]?write\b", executable):
        violations.append("package-writing token permission")
    if re.search(r"\bpermissions['\"]?\s*:\s*['\"]?write-all\b", executable):
        violations.append("write-all token permission")
    if re.search(r"\bimages\.py['\"]?\s+publish\b", executable):
        violations.append("common image release publication")

    # A PAT or a reusable login can bypass the GITHUB_TOKEN permission check.
    # Reject the supported direct publication mechanisms for the private
    # destinations too, while allowing metadata reads and local image builds.
    if any(target in executable for target in TARGETS):
        if re.search(r"\b(?:docker\s+(?:image\s+)?push|oras\s+push|skopeo\s+copy)\b",
                     executable):
            violations.append("direct private-target publication")
        if re.search(r"\bdocker\s+buildx\s+(?:build|bake)\b[^\n]*\s--push\b",
                     executable):
            violations.append("buildx private-target publication")
        if ("docker/build-push-action@" in executable and
                re.search(r"\bpush\s*:\s*['\"]?true\b", executable)):
            violations.append("build action private-target publication")
    return violations


class ContainerPublishingAuthorityTests(unittest.TestCase):
    def test_all_public_workflows_leave_publication_to_private_repository(self):
        paths = sorted(set(WORKFLOWS.glob("*.yml")) | set(WORKFLOWS.glob("*.yaml")))
        self.assertTrue(paths, "Expected the public qualification workflows")
        violations = {path.name: publication_violations(path.read_text()) for path in paths}
        self.assertEqual({name: reasons for name, reasons in violations.items() if reasons}, {})

    def test_permission_grants_are_detected_without_a_known_workflow_filename(self):
        for permissions in (
                "permissions:\n  packages: write\n",
                "permissions: {contents: read, packages: 'write'}\n",
                '"permissions": {"packages": "write"}\n',
                "jobs:\n  renamed:\n    permissions:\n      packages: write\n",
                'permissions: "write-all"\n'):
            with self.subTest(permissions=permissions):
                self.assertTrue(publication_violations(permissions))

    def test_common_release_command_is_detected_with_read_only_token_permissions(self):
        workflow = """permissions: {contents: read}
jobs:
  renamed:
    steps:
      - run: |
          python3 deploy/docker-services/images.py \\
            publish --lock release/images.lock.json \\
            --registry ghcr.io --namespace owner --repository-prefix biomerte-
"""
        self.assertIn("common image release publication", publication_violations(workflow))

    def test_explicit_private_target_pushes_are_detected_without_package_permission(self):
        for target in TARGETS:
            for command in ('docker push "$IMAGE"', 'docker image push "$IMAGE"',
                            'oras push "$IMAGE"', 'skopeo copy local "$IMAGE"',
                            'docker buildx build --tag "$IMAGE" --push .',
                            'docker buildx bake --push'):
                workflow = ('permissions: {contents: read}\nenv:\n'
                            '  IMAGE: ghcr.io/owner/' + target + ':source-linux-arm64\n'
                            'jobs:\n  renamed:\n    steps:\n      - run: ' + command + '\n')
                with self.subTest(target=target, command=command):
                    self.assertTrue(publication_violations(workflow))

    def test_build_action_push_is_detected(self):
        workflow = """permissions: {contents: read}
jobs:
  renamed:
    steps:
      - uses: docker/build-push-action@pinned-version
        with:
          tags: ghcr.io/owner/biomerte-service-runner:source-linux-arm64
          push: true
"""
        self.assertIn("build action private-target publication", publication_violations(workflow))

    def test_read_only_checks_and_local_builds_remain_allowed(self):
        workflow = """permissions:
  contents: read
  packages: read
# Retired permissions: write-all and docker push are intentionally absent.
jobs:
  qualify:
    steps:
      - run: |
          docker manifest inspect ghcr.io/owner/biomerte-service-runner:source-linux-arm64
          python3 deploy/docker-services/images.py build --revision "$SOURCE_COMMIT" \\
            --image service-runner --platform linux/arm64 --platform linux/arm/v7 --output-dir release
          python3 deploy/docker-services/images.py verify --lock release/images.lock.json
"""
        self.assertEqual(publication_violations(workflow), [])


if __name__ == "__main__":
    unittest.main()
