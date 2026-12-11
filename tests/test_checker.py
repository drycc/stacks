"""Pure version-discovery tests for scripts/checker.py.

normalize_version extracts the stack version from an upstream tag name;
discover_candidates lists upstream release candidates for a stack without
ever creating tags or issues in drycc/stacks.

Run: .venv/bin/python -m unittest discover -s tests -p 'test_checker.py' -v
"""

import os
import re
import sys
import unittest
import warnings
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import checker  # noqa: E402


GITHUB_STACK = "fakegithub"
GITHUB_INFO = {
    "name": "fake",
    "type": "github",
    "owner": "fakeorg",
    "match": r"^v?[0-9]{1,}\.[0-9]{1,}\.[0-9]{1,}$",
}
COMMIT_URL = "https://api.github.com/repos/fakeorg/fake/commits/c3"


def edge(name, oid, date=None):
    """Build a GraphQL tag edge; without a date the tag is lightweight and
    the commit date must be resolved via a REST lookup."""
    target = {"oid": oid}
    if date is not None:
        target["tagger"] = {"date": date}
    return {"node": {"name": name, "target": target}}


DEFAULT_EDGES = [
    edge("v1.2.4", "a1", "2026-11-04T10:00:00Z"),  # matched, annotated
    edge("nightly", "b2", "2026-11-03T09:00:00Z"),  # not matched by regex
    edge("v1.2.3", "c3"),  # matched, lightweight -> REST commit date
    edge("1.2.3", "d4", "2026-11-01T08:00:00Z"),  # matched, same version as above
    edge("v1.0.0", "e5", "2026-08-01T07:00:00Z"),  # matched, older than 7 days
]


class FakeResponse:
    def __init__(self, payload=None, text="", status_code=200):
        self._payload = payload
        self.text = text
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %d" % self.status_code)


class FakeSession:
    """Serves canned responses per URL and records every request."""

    def __init__(self, gets=None, posts=None, heads=None):
        self.requests = []
        self._gets = gets or {}
        self._posts = posts or {}
        self._heads = heads or {}

    def get(self, url, **kwargs):
        self.requests.append(("GET", url))
        return FakeResponse(**self._gets[url])

    def post(self, url, **kwargs):
        self.requests.append(("POST", url))
        return FakeResponse(**self._posts[url])

    def head(self, url, **kwargs):
        self.requests.append(("HEAD", url))
        return FakeResponse(**self._heads[url])


class StrictRequests:
    """Stands in for the requests module: any call is a test failure."""

    def _fail(self, method, url):
        raise AssertionError("checker.requests.%s(%s) must not be called" % (method, url))

    def get(self, url, **kwargs):
        self._fail("get", url)

    def post(self, url, **kwargs):
        self._fail("post", url)

    def head(self, url, **kwargs):
        self._fail("head", url)


def graphql_response(edges):
    return {"payload": {"data": {"repository": {"refs": {"edges": edges}}}}}


def github_session(edges=DEFAULT_EDGES, heads=None):
    return FakeSession(
        gets={COMMIT_URL: {"payload": {"commit": {"author": {"date": "2026-11-02T12:00:00Z"}}}}},
        posts={"https://api.github.com/graphql": graphql_response(edges)},
        heads=heads,
    )


class NormalizeVersionTest(unittest.TestCase):
    def test_normalizes_upstream_tag_names(self):
        cases = [
            ("v0.9.3", "0.9.3"),
            ("1.0.4", "1.0.4"),
            ("jq-1.8.2", "1.8.2"),
            ("OTP-29.1.1", "29.1.1"),
            ("release-1.31.8", "1.31.8"),
            ("v2.1.0-alpine", "2.1.0"),
        ]
        for tag_name, expected in cases:
            with self.subTest(tag_name=tag_name):
                self.assertEqual(checker.normalize_version(tag_name), expected)


class ObjectKeyTest(unittest.TestCase):
    def test_matches_the_upload_layout(self):
        self.assertEqual(
            checker.object_key("nginx", "1.31.8", "amd64", "debian-13"),
            "stacks/nginx/nginx-1.31.8-linux-amd64-debian-13.tar.gz",
        )


class GithubDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self._orig_table = dict(checker.repo_info_table)
        self._orig_requests = checker.requests
        checker.repo_info_table[GITHUB_STACK] = dict(GITHUB_INFO)
        checker.requests = StrictRequests()

    def tearDown(self):
        checker.repo_info_table.clear()
        checker.repo_info_table.update(self._orig_table)
        checker.requests = self._orig_requests

    def test_filters_unmatched_tags_and_keeps_order_and_dates(self):
        candidates = checker.discover_candidates(GITHUB_STACK, session=github_session())
        self.assertEqual(
            candidates,
            [
                {
                    "stack": GITHUB_STACK,
                    "version": "1.2.4",
                    "upstream": "v1.2.4",
                    "date": datetime(2026, 11, 4, 10, 0, tzinfo=timezone.utc),
                },
                {
                    "stack": GITHUB_STACK,
                    "version": "1.2.3",
                    "upstream": "v1.2.3",
                    "date": datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc),
                },
                {
                    "stack": GITHUB_STACK,
                    "version": "1.0.0",
                    "upstream": "v1.0.0",
                    "date": datetime(2026, 8, 1, 7, 0, tzinfo=timezone.utc),
                },
            ],
        )

    def test_dedupes_tags_that_normalize_to_the_same_version(self):
        candidates = checker.discover_candidates(GITHUB_STACK, session=github_session())
        versions = [candidate["version"] for candidate in candidates]
        self.assertEqual(versions, ["1.2.4", "1.2.3", "1.0.0"])

    def test_discovers_tags_older_than_seven_days(self):
        edges = [edge("v1.0.0", "x1", "2024-01-01T00:00:00Z")]
        candidates = checker.discover_candidates(GITHUB_STACK, session=github_session(edges))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["version"], "1.0.0")

    def test_does_not_touch_drycc_stacks(self):
        session = github_session()
        checker.discover_candidates(GITHUB_STACK, session=session)
        urls = [url for _, url in session.requests]
        self.assertTrue(urls)
        for url in urls:
            self.assertNotIn("drycc/stacks", url)


class HaproxyDiscoveryTest(unittest.TestCase):
    def test_discovers_only_stable_numeric_releases(self):
        self.assertIn("haproxy", checker.repo_info_table)
        edges = [
            edge("v3.5-dev12", "a1", "2026-11-16T10:00:00Z"),
            edge("v3.4.0", "a2", "2026-11-15T10:00:00Z"),
            edge("v3.4", "a3", "2026-11-14T10:00:00Z"),
            edge("v3.3.1", "a4", "2026-11-13T10:00:00Z"),
        ]
        candidates = checker.discover_candidates(
            "haproxy", session=github_session(edges)
        )
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["3.4.0", "3.3.1"],
        )


class GvisorDiscoveryTest(unittest.TestCase):
    def test_discovers_normalized_point_releases(self):
        self.assertIn("gvisor", checker.repo_info_table)
        edges = [
            edge("release-20261207.3", "a3", "2026-12-10T12:32:33Z"),
            edge("release-20261207.2", "a2", "2026-12-09T11:05:29Z"),
            edge("release-20261207", "a1", "2026-12-08T10:00:00Z"),  # unmatched
        ]
        candidates = checker.discover_candidates("gvisor", session=github_session(edges))
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["20261207.3", "20261207.2"],
        )
        self.assertEqual(candidates[0]["upstream"], "release-20261207.3")


class MongodbDiscoveryTest(unittest.TestCase):
    def test_skips_versions_that_require_unavailable_openssl1(self):
        edges = [
            edge("r5.0.35", "a5", "2026-11-10T10:00:00Z"),
            edge("r6.0.30", "a6", "2026-11-09T10:00:00Z"),
        ]
        candidates = checker.discover_candidates(
            "mongodb", session=github_session(edges)
        )
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["6.0.30"],
        )


class PostgresqlDiscoveryTest(unittest.TestCase):
    EDGES = [
        edge("REL_18_7", "a7", "2026-11-09T20:09:29Z"),
        edge("REL_18_6", "a6", "2026-11-08T20:09:29Z"),
    ]
    SOURCE_18_7 = (
        "https://ftp.postgresql.org/pub/source/v18.7/postgresql-18.7.tar.gz"
    )
    SOURCE_18_6 = (
        "https://ftp.postgresql.org/pub/source/v18.6/postgresql-18.6.tar.gz"
    )

    def setUp(self):
        self._orig_requests = checker.requests
        checker.requests = StrictRequests()

    def tearDown(self):
        checker.requests = self._orig_requests

    def test_skips_git_tag_until_official_source_is_published(self):
        session = github_session(
            self.EDGES,
            heads={
                self.SOURCE_18_7: {"status_code": 404},
                self.SOURCE_18_6: {"status_code": 200},
            },
        )
        candidates = checker.discover_candidates("postgresql", session=session)
        self.assertEqual(
            candidates,
            [
                {
                    "stack": "postgresql",
                    "version": "18.6",
                    "upstream": "REL_18_6",
                    "date": datetime(2026, 11, 8, 20, 9, 29, tzinfo=timezone.utc),
                },
            ],
        )

    def test_source_server_errors_abort_discovery(self):
        session = github_session(
            self.EDGES,
            heads={self.SOURCE_18_7: {"status_code": 500}},
        )
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            checker.discover_candidates("postgresql", session=session)


class TelegrafDiscoveryTest(unittest.TestCase):
    EDGES = [
        edge("v1.40.4", "a4", "2026-11-23T19:53:42Z"),
        edge("v1.40.3", "a3", "2026-10-20T10:00:00Z"),
    ]
    SOURCE_1_40_4 = (
        "https://dl.influxdata.com/telegraf/releases/"
        "telegraf-1.40.4_linux_amd64.tar.gz"
    )
    SOURCE_1_40_3 = (
        "https://dl.influxdata.com/telegraf/releases/"
        "telegraf-1.40.3_linux_amd64.tar.gz"
    )

    def setUp(self):
        self._orig_requests = checker.requests
        checker.requests = StrictRequests()

    def tearDown(self):
        checker.requests = self._orig_requests

    def test_skips_git_tag_until_official_archive_is_published(self):
        session = github_session(
            self.EDGES,
            heads={
                self.SOURCE_1_40_4: {"status_code": 404},
                self.SOURCE_1_40_3: {"status_code": 200},
            },
        )
        candidates = checker.discover_candidates("telegraf", session=session)
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["1.40.3"],
        )


class MountpointS3DiscoveryTest(unittest.TestCase):
    """mountpoint-s3 pushes the v-tag before publishing binaries: tag
    v1.26.0 existed on GitHub while the release tarball was still absent
    from s3.amazonaws.com/mountpoint-s3-release, and S3 answers
    anonymous requests for missing keys with 403 AccessDenied instead
    of 404. Discovery must skip the tag until the archive is published,
    so the build is only requested once its download URL works."""

    EDGES = [
        edge("v1.26.0", "a7", "2026-12-08T20:00:00Z"),
        edge("v1.25.0", "a6", "2026-12-01T20:00:00Z"),
    ]
    SOURCE_1_26_0 = (
        "https://s3.amazonaws.com/mountpoint-s3-release/1.26.0/"
        "x86_64/mount-s3-1.26.0-x86_64.tar.gz"
    )
    SOURCE_1_25_0 = (
        "https://s3.amazonaws.com/mountpoint-s3-release/1.25.0/"
        "x86_64/mount-s3-1.25.0-x86_64.tar.gz"
    )

    def setUp(self):
        self._orig_requests = checker.requests
        checker.requests = StrictRequests()

    def tearDown(self):
        checker.requests = self._orig_requests

    def test_skips_tag_while_s3_archive_is_missing(self):
        session = github_session(
            self.EDGES,
            heads={
                self.SOURCE_1_26_0: {"status_code": 403},
                self.SOURCE_1_25_0: {"status_code": 200},
            },
        )
        candidates = checker.discover_candidates("mountpoint-s3", session=session)
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["1.25.0"],
        )

    def test_source_server_errors_abort_discovery(self):
        session = github_session(
            self.EDGES,
            heads={self.SOURCE_1_26_0: {"status_code": 500}},
        )
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            checker.discover_candidates("mountpoint-s3", session=session)


class UrlDiscoveryTest(unittest.TestCase):
    URL_STACK = "fakeurl"
    URL_INFO = {
        "url": "https://example.com/downloads",
        "type": "url",
        "search": r"example-[0-9]{1,}\.[0-9]{1,}\.[0-9]{1,}\.tar\.gz",
        "version": r"[0-9]{1,}\.[0-9]{1,}\.[0-9]{1,}",
    }
    HTML = (
        "links: example-2.0.0.tar.gz example-1.9.1.tar.gz "
        "dup: example-1.9.1.tar.gz skip: example-nightly.tar.gz skip: example-2.0.tar.gz"
    )

    def setUp(self):
        self._orig_table = dict(checker.repo_info_table)
        self._orig_requests = checker.requests
        checker.repo_info_table[self.URL_STACK] = dict(self.URL_INFO)
        checker.requests = StrictRequests()

    def tearDown(self):
        checker.repo_info_table.clear()
        checker.repo_info_table.update(self._orig_table)
        checker.requests = self._orig_requests

    def test_discovers_versions_from_page(self):
        session = FakeSession(gets={self.URL_INFO["url"]: {"text": self.HTML}})
        candidates = checker.discover_candidates(self.URL_STACK, session=session)
        self.assertEqual(
            {candidate["version"] for candidate in candidates},
            {"2.0.0", "1.9.1"},
        )
        for candidate in candidates:
            self.assertEqual(candidate["stack"], self.URL_STACK)
            self.assertEqual(candidate["upstream"], candidate["version"])
            self.assertIsNone(candidate["date"])


class RepoInfoTableTest(unittest.TestCase):
    def test_covers_every_stack_directory(self):
        stacks_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "stacks"
        )
        stack_dirs = {
            name
            for name in os.listdir(stacks_dir)
            if os.path.isdir(os.path.join(stacks_dir, name))
        }
        # main() iterates the stack directories, so every directory needs an
        # entry; an entry without a directory is dead configuration and an
        # entry is missing a stack silently fails discovery, so require an
        # exact match.
        self.assertEqual(stack_dirs, set(checker.repo_info_table.keys()))


class JqTagPatternTest(unittest.TestCase):
    """jq upstream tags look like jq-1.7.1, with rc suffixes for
    pre-releases (jq-1.7rc1) and a plain semver shape since the jqlang
    move. The match pattern must accept the former and reject the
    latter, or rc tags would leak into the discovery candidates."""

    def setUp(self):
        self.pattern = checker.repo_info_table["jq"]["match"]

    def test_matches_stable_jq_tags(self):
        stable_tags = [
            "jq-1.6",
            "jq-1.7",
            "jq-1.7.1",
            "jq-1.8.0",
            "jq-1.8.1",
            "jq-1.8.2",
        ]
        for tag in stable_tags:
            with self.subTest(tag=tag):
                self.assertIsNotNone(re.fullmatch(self.pattern, tag))

    def test_rejects_unstable_or_malformed_jq_tags(self):
        unstable_tags = [
            "jq-1.7rc1",
            "jq-1.7rc2",
            "jq-1.8.2rc1",
            "jq-1.7.",
            "jq-1.8.2.1",
            "1.8.2",
        ]
        for tag in unstable_tags:
            with self.subTest(tag=tag):
                self.assertIsNone(re.fullmatch(self.pattern, tag))


class MountpointS3TagPatternTest(unittest.TestCase):
    """mountpoint-s3 publishes two tag styles per release: v1.25.0 and
    mountpoint-s3-1.25.0, both pointing at the same commit. Only the
    v-style tag may match: normalize_version stops its prefix strip at
    the first digit, so "mountpoint-s3-1.25.0" would normalize to the
    wrong version "3.1.25.0". The release binaries are published under
    the v-tag version on s3.amazonaws.com/mountpoint-s3-release."""

    def setUp(self):
        self.pattern = checker.repo_info_table["mountpoint-s3"]["match"]

    def test_matches_stable_v_tags(self):
        for tag in ["v1.0.0", "v1.22.3", "v1.25.0"]:
            with self.subTest(tag=tag):
                self.assertIsNotNone(re.fullmatch(self.pattern, tag))

    def test_rejects_prefixed_and_unstable_tags(self):
        for tag in ["mountpoint-s3-1.25.0", "1.25.0", "v1.25.0-rc1"]:
            with self.subTest(tag=tag):
                self.assertIsNone(re.fullmatch(self.pattern, tag))


class WalGTagPatternTest(unittest.TestCase):
    """wal-g upstream tags are three-component semver (v3.0.11), with
    rc suffixed tags for pre-releases (v2.0.2-rc1). The old pattern
    "^v[0-9]{1,}\\.[0-9]{1,}\\.?[0-9]{0}$" only matched two-component
    tags with an optional trailing dot ("v1.1" / "v1.1."), because
    [0-9]{0} matches the empty string, so no wal-g tag ever matched
    and discovery always returned nothing."""

    def setUp(self):
        self.pattern = checker.repo_info_table["wal-g"]["match"]

    def test_matches_stable_wal_g_tags(self):
        for tag in ["v2.0.0", "v2.0.1", "v3.0.9", "v3.0.10", "v3.0.11"]:
            with self.subTest(tag=tag):
                self.assertIsNotNone(re.fullmatch(self.pattern, tag))

    def test_rejects_rc_and_malformed_tags(self):
        for tag in ["v2.0.2-rc1", "v3.0.10.", "v1.1", "3.0.10", "v3.0"]:
            with self.subTest(tag=tag):
                self.assertIsNone(re.fullmatch(self.pattern, tag))


class GvisorTagPatternTest(unittest.TestCase):
    """gVisor tags point releases as release-<yyyymmdd>.<n>. The leading
    alphabetic prefix strips cleanly (normalize_version stops at the first
    digit), so "release-20261207.3" normalizes to "20261207.3". The pattern
    must reject tags without the point-release component or with pre-release
    suffixes: build.sh reconstructs the download URL as
    release-${STACK_VERSION}, so a version those tags normalize to has no
    published archive."""

    def setUp(self):
        self.pattern = checker.repo_info_table["gvisor"]["match"]

    def test_matches_stable_release_tags(self):
        for tag in [
            "release-20261207.0",
            "release-20261207.3",
            "release-20261123.2",
            "release-20250101.10",
        ]:
            with self.subTest(tag=tag):
                self.assertIsNotNone(re.fullmatch(self.pattern, tag))

    def test_rejects_unstable_or_malformed_tags(self):
        for tag in [
            "release-20261207",
            "20261207.3",
            "release-20261207.3-rc1",
            "release-20261207.3.4",
            "master",
        ]:
            with self.subTest(tag=tag):
                self.assertIsNone(re.fullmatch(self.pattern, tag))

    def test_normalizes_to_the_point_release_version(self):
        self.assertEqual(
            checker.normalize_version("release-20261207.3"), "20261207.3"
        )


class VersionSeriesTest(unittest.TestCase):
    """The retention series drops only the final dot-separated component,
    so independently maintained tracks each get their own newest-N window."""

    def test_drops_the_last_component(self):
        cases = {
            "13.4": "13",
            "8.0.1": "8.0",
            "7.18.2": "7.18",
            "4.52": "4",
            "24.3.4.147": "24.3.4",
            "2023.07.18.21.05.38": "2023.07.18.21.05",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(checker.version_series(value), expected)

    def test_a_version_without_a_dot_is_its_own_series(self):
        self.assertEqual(checker.version_series("17"), "17")
        self.assertEqual(checker.version_series("23_2_5"), "23_2_5")


class RetentionKeepTest(unittest.TestCase):
    """retention_keep provides the shared semantic ordering: the nightly
    planner applies it to candidates newer than the current OSS boundary,
    and the cleaner applies it to existing versions. The planner's
    roll-forward rule guarantees cleanup never schedules a rebuild."""

    def test_keeps_the_newest_versions_by_semantic_order(self):
        kept = checker.retention_keep(["1.9.0", "1.10.0", "1.31.0", "1.8.0"], 3)
        self.assertEqual(kept, ["1.31.0", "1.10.0", "1.9.0"])

    def test_semantic_not_lexicographic_order(self):
        # lexicographic order ranks "1.9.0" above "1.10.0" and would keep
        # the old series while dropping the newest minor line
        kept = checker.retention_keep(["1.7.0", "1.8.0", "1.9.0", "1.10.0"], 3)
        self.assertEqual(kept, ["1.10.0", "1.9.0", "1.8.0"])

    def test_fewer_versions_than_the_count_keeps_everything(self):
        kept = checker.retention_keep(["4.9", "4.52"], 3)
        self.assertEqual(kept, ["4.52", "4.9"])

    def test_unparseable_versions_are_always_kept(self):
        # their age is unknown, so dropping them would be a guess
        kept = checker.retention_keep(["1.0.0", "not-a-version!", "0.9.0"], 1)
        self.assertEqual(kept, ["1.0.0", "not-a-version!"])

    def test_count_below_one_is_rejected(self):
        with self.assertRaises(ValueError):
            checker.retention_keep(["1.0.0"], 0)

    def test_default_retention_keeps_two_patches(self):
        versions = ["1.0.%d" % i for i in range(8)]
        kept = checker.retention_keep(versions)
        self.assertEqual(kept, ["1.0.7", "1.0.6"])


class RetentionWindowTest(unittest.TestCase):
    """The shared window limits majors, then minors, then patches."""

    def setUp(self):
        self.versions = [
            "6.0.0", "6.1.0", "6.2.0",
            "7.0.0", "7.0.1", "7.1.0", "7.2.0",
            "8.0.0", "8.1.0", "8.1.1", "8.1.2", "8.2.0",
            "9.0.0", "9.1.0", "9.2.0", "9.2.1", "9.2.2",
            "10.0.0",
        ]

    def test_default_window_keeps_three_majors_two_minors_and_two_patches(self):
        kept = checker.retention_window(self.versions)
        self.assertEqual(
            kept,
            [
                "10.0.0",
                "9.2.2", "9.2.1", "9.1.0",
                "8.2.0", "8.1.2", "8.1.1",
            ],
        )

    def test_custom_window_limits_every_level(self):
        kept = checker.retention_window(
            self.versions, major_count=2, minor_count=1, patch_count=1,
        )
        self.assertEqual(kept, ["10.0.0", "9.2.2"])

    def test_unparseable_versions_are_always_kept(self):
        kept = checker.retention_window(
            ["1.0.0", "not-a-version!"], major_count=1, minor_count=1, patch_count=1,
        )
        self.assertEqual(kept, ["1.0.0", "not-a-version!"])

    def test_every_count_below_one_is_rejected(self):
        for counts in (
            {"major_count": 0},
            {"minor_count": 0},
            {"patch_count": 0},
        ):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                checker.retention_window(["1.0.0"], **counts)


class NoSideEffectsTest(unittest.TestCase):
    """checker.py is a pure discovery library.

    The nightly reconcile flow replaced the old checker that created
    drycc/stacks tags and "new build for ..." issues. Those mutation
    entry points must not grow back.
    """

    def test_has_no_drycc_mutation_entry_points(self):
        for name in (
            "create_github_tag",
            "create_github_issue",
            "check_github_version",
            "check_url_version",
            "main",
        ):
            with self.subTest(function=name):
                self.assertFalse(hasattr(checker, name))

    def test_module_is_not_runnable(self):
        self.assertIsNone(getattr(checker, "__main__", None))
        source = open(checker.__file__).read()
        self.assertNotIn('__name__ == "__main__"', source)

    def test_regexes_compile_without_syntax_warnings(self):
        with open(checker.__file__) as source_file:
            source = source_file.read()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", SyntaxWarning)
            compile(source, checker.__file__, "exec")
        messages = [
            str(item.message) for item in caught
            if issubclass(item.category, SyntaxWarning)
        ]
        self.assertEqual(messages, [])

    def test_only_supported_types(self):
        for stack, info in checker.repo_info_table.items():
            with self.subTest(stack=stack):
                self.assertIn(info["type"], ("github", "url"))


if __name__ == "__main__":
    unittest.main()
