# Container image releases before and after a registry

The existing service coordinator and Docker supervisor remain the deployment mechanism. This utility supplies immutable image references. It does not provision a registry, start a service, copy a controller database, or declare a standby ready.

## Build and preserve a release now

Use Python 3.9+ on the build host and a committed source revision. The utility exports that Git tree into an isolated build context, excluding ignored credentials, runtime state, model files and unrelated workspace files. OCI labels identify source and revision. Public base images are resolved to the requested platform's registry manifest digest before building, avoiding ambiguous multi-architecture tags in classic Docker stores.

Build architectures sequentially with the existing Docker daemon. A classic image store loads one architecture per build. The initial catalog contains the supervisor and service authority; add qualified application Dockerfiles as they are migrated.

    python3 deploy/docker-services/images.py build \
      --image service-runner --image service-authority \
      --platform linux/arm64 --platform linux/arm/v7 \
      --output-dir /absolute/path/to/image-releases/REVISION

The repeated platform arguments build both architectures sequentially into one release lock. A build does not qualify an unavailable Pi's kernel, hardware, state, network or authority behavior.

Each output directory contains Docker-loadable archives and images.lock.json. The lock records exact source commit/URL, base image digest, platform, immutable local image ID and archive size/SHA-256. It remains incomplete until all requested builds and smoke checks succeed.

    python3 deploy/docker-services/images.py verify \
      --lock /absolute/path/to/image-releases/REVISION/images.lock.json

Transfer archives and lock to an eligible host, verify there, then use docker load --input IMAGE.tar and check the expected local image ID. The existing runner prepares the image before advertising eligibility.

Use render --image NAME --template SERVICE.json --lock LOCK --local --output MANIFEST.json to fill an existing manifest's image map and recompute its revision. The rendered image map contains exactly the platforms in the selected release lock; a one-platform lock produces a one-platform manifest. Use a combined lock to retain both Mac and Pi architecture entries. Local IDs require preloading on every eligible host. Rendering does not submit or activate the manifest.

## Connect a registry later

Create the repository/namespace at the chosen registry when available. Use Docker's credential helper or docker login --password-stdin outside the build. Credentials never belong in images, build arguments, manifests, commits or release locks.

    python3 deploy/docker-services/images.py publish \
      --lock /absolute/path/to/image-releases/REVISION/images.lock.json \
      --registry ACTUAL_REGISTRY_HOST --namespace ACTUAL_NAMESPACE

Publishing uses local immutable images and records each confirmed push digest as repository@sha256:digest. Separate architecture variants match the existing supervisor's platform selection. No mutable latest tag or new distribution service is required.

Render without --local after publication to select registry digests. Deploy using the existing revision-checked manage.py declare command and applicable state/effect adapters. Registry availability alone does not establish state portability, freshness, health or cross-host failover.

## Operational boundaries

Keep the controller, independent maintenance route, updater, host terminal, Docker host adapter and native accelerator adapters available during application replacement. Images contain code; private configuration and authoritative state use existing private bindings and qualified state adapters.

Docker's Linux VM has less free disk than the native host. Use shared lightweight layers, sequential builds and guest-space observations. This utility never prunes data, changes the storage mode or restarts the daemon.

## One private GHCR publisher for qualified main

The authoritative workflow for these images is
[Publish qualified BiomeRTE main images](https://github.com/michaelrolphone-cmyk/BiomeRTE-Container-Registry/blob/main/.github/workflows/publish-qualified-main.yml)
in the private `michaelrolphone-cmyk/BiomeRTE-Container-Registry` repository.
This public source repository runs qualification and provides the common image
tools. Its former `.github/workflows/ghcr.yml` publication route is retired.
The historical pilot/import routes in the private repository are retired too;
they are evidence of earlier releases, not alternative publishers.

Scheduled runs select source `main` once and retain its full commit throughout
the run. Manual dispatch can supply an exact 40-character `source_commit` to
recover an older qualified revision; an omitted value selects current source
`main`. A requested commit must be reachable from source `main`. A branch name,
short SHA, fork or pull-request result is not publication authority. The latest
applicable push qualification for that exact main commit must have succeeded;
a newer pending or failed qualification blocks publication. Qualification and
private repository/package metadata are checked again immediately before any
push. Advancing `main` during a build does not change the selected source.

The private publisher builds and smoke-tests service-runner, service-authority
and portable-services for both linux/arm64 and linux/arm/v7 through the common
tool above. The catalog's existing linux/amd64 support remains available to
explicit builds. OCI source labels continue to identify the public BiomeRTE
source and its full revision; they must not be changed to claim that the private
publishing repository supplied the application source.

Each selected revision has six required registry targets. A matching tag name
alone is insufficient evidence: the publisher verifies immutable manifest and
configuration digests, the full source revision and URL, logical image ID and
platform. Confirmed absence is distinguished from authorization, transport or
registry errors. An existing target with mismatched provenance fails closed.
Retries retain verified existing targets and their digests while repairing
missing targets, rather than overwriting a previously published image merely
because another target is absent.

The workflow retains nonsecret source, qualification, publisher identity,
privacy and per-target digest receipts for successful publication, an already
complete release, waiting for qualification, and partial failure. Copy these
receipts into the deployment's retained release records. A partial push
preserves every confirmed digest; a green workflow or a successful build alone
does not prove that all six targets were published. Image archives are not
uploaded to this public repository's Actions artifacts. Publication does not
activate or replace any workload.

The private workflow uses its own built-in GITHUB_TOKEN with packages:write;
the public source workflow does not receive package-writing authority. Registry
credentials are supplied only to the checks/login/publish operations, never to
image build arguments, source labels, archives or receipts, and the job removes
its registry login afterward. The publisher's exact identity and private
visibility must be verified even when all destination packages already exist.
Every existing destination must also be verified private. An absent package is
allowed only after the actual publishing repository is verified private through
the GitHub API. The workflow repository comes from GITHUB_REPOSITORY; an explicit
--repository cannot override that identity. Missing publishing context and
public, internal, or unknown repository visibility fail before any push.

GitHub Actions creation using GITHUB_TOKEN inherits the publishing repository's
visibility and permissions. It must not rely on the generic Container registry
default-private statement. First creation and subsequent publication both belong
in the verified private publishing repository. A second check verifies all packages
are private after publication. An unreadable or nonprivate destination fails
the run rather than changing visibility; errors report the actual visibility.
Private publishing-repository metadata is a first-creation precondition, not
proof of the created package's visibility. Retain postflight and verify anonymous
access is denied before treating a release as private. The bootstrap evidence
below verifies this combination for the initial service-runner image while
preserving its truthful public-source OCI label.
See GitHub's Actions-specific defaults:
https://docs.github.com/en/packages/managing-github-packages-using-github-actions-workflows/publishing-and-installing-a-package-with-github-actions#default-permissions-and-access-settings-for-packages-modified-through-workflows

The private workflow publishes to these destinations. Build and render keep the
logical IDs; publish uses --repository-prefix biomerte-, and every private
preflight/postflight names the actual destination package.

| Logical image ID | Registry repository |
| --- | --- |
| service-runner | ghcr.io/michaelrolphone-cmyk/biomerte-service-runner |
| service-authority | ghcr.io/michaelrolphone-cmyk/biomerte-service-authority |
| portable-services | ghcr.io/michaelrolphone-cmyk/biomerte-portable-services |

### Historical bootstrap evidence and Actions access

The private publisher is
[michaelrolphone-cmyk/BiomeRTE-Container-Registry](https://github.com/michaelrolphone-cmyk/BiomeRTE-Container-Registry),
repository ID 1464834784. Its private visibility and identity were checked
through the GitHub API before publication. The
[initial pilot run](https://github.com/michaelrolphone-cmyk/BiomeRTE-Container-Registry/actions/runs/44653069214)
imported the already-qualified service-runner ARM64 image without rebuilding or
changing its source labels. It verified package ID 17087654 as private and
independently observed a fresh anonymous GHCR token request denied with HTTP 401.
Its immutable destination is:

    ghcr.io/michaelrolphone-cmyk/biomerte-service-runner@sha256:92d1d9803249b55ad2588b88291d033b3763a648de1ceeda095e394651ce6c05

This proves the pilot's private publication through the bootstrap repository.
It does not establish publication of a different revision, either of the other
two images, or the ARMv7 target. The observed pilot package's repository
association was null, so source labels and bootstrap success must not be treated
as an Actions permission grant.

Each existing private package must permit the
`michaelrolphone-cmyk/BiomeRTE-Container-Registry` workflow to publish under
Package settings > Manage Actions access. Keep visibility private. This Actions
grant is separate from connecting a package to a source repository. A successful
read-only probe establishes read access; it does not establish Write access or
a completed publication. The retired instructions to grant this public
`BiomeRTE` source repository Write access no longer apply. This correction does
not change package visibility or existing access settings.
See [GitHub's workflow-access instructions](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility#ensuring-workflow-access-to-your-package).

If the private publisher's token cannot verify a destination, the initial
preflight fails closed. The public source repository cannot create an absent
private destination through the guarded helper. Private host pulls
also need their own read:packages credential; the Actions permission grant does
not supply persistent host credentials.

### Release receipts

Tags retain the source commit prefix and platform; deployment references use
the full confirmed registry digest. The same private-visibility guard is
available to dependent image workflows:

    python3 deploy/docker-services/ghcr.py private --owner OWNER --image IMAGE \
      --output private-before.json
    python3 deploy/docker-services/ghcr.py private --owner OWNER --image IMAGE \
      --require-existing --output private-after.json

GH_TOKEN authorizes these read-only GitHub checks. It never enters a receipt.
For platform builds qualified separately, combine exact-source releases with:

    python3 deploy/docker-services/images.py combine \
      --lock /path/to/arm64/images.lock.json \
      --lock /path/to/amd64/images.lock.json \
      --output-dir /path/to/combined

Combine validates every input archive and matching source/top-level provenance,
rejects duplicate targets, preserves per-image metadata, and rechecks copied
archives before completing the combined lock. It neither rebuilds nor publishes.

Private deployment pulls need separate read:packages credentials. The Actions
publication token is job-scoped and must not be copied to a persistent host.
A registry release does not establish physical Pi compatibility or state/effect
handoff for Rover and ToF.

## Separate registry names from logical image IDs

An optional --repository-prefix changes only the registry repository name at
publication. For example, --repository-prefix biomerte- publishes logical image
service-runner as ghcr.io/OWNER/biomerte-service-runner. The default empty prefix
preserves existing names. Prefixes cannot contain slashes, credentials, ports or
uppercase characters.

The original logical ID, exact source/commit/platform labels and image ID remain
unchanged and are all checked before any tag or push. The confirmed registry_ref
records the actual destination; render continues selecting the logical image ID.
For a prefixed destination, the GHCR private guard's --image must name the actual
registry package (for example biomerte-service-runner), while build/render keep
using the logical ID service-runner. The private publisher explicitly selects
the biomerte- prefix; other callers retain the default naming unless
they supply the option.
