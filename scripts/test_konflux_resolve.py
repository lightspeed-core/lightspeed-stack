"""Unit tests for resolving and writing Konflux build requirements."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from typing import Final

import pytest
from pytest_mock import MockerFixture

from scripts import konflux_resolve

RHOAI_INDEX: Final = "https://packages.redhat.com/simple/"
PYPI_INDEX: Final = "https://pypi.org/simple/"
RHOAI_HASH: Final = "a" * 64
SDIST_HASH: Final = "b" * 64
WHEEL_HASH: Final = "c" * 64


def package_page(*files: tuple[str, str]) -> str:
    """Build a simple index page from distribution filenames and hashes."""
    return "\n".join(
        f'<a href="/files/{filename}#sha256={digest}">{filename}</a>'
        for filename, digest in files
    )


@pytest.fixture
def index_pages(mocker: MockerFixture) -> dict[str, str]:
    """Serve test pages and reject unexpected HTTP requests."""
    pages: dict[str, str] = {}

    def open_url(url: str, *, timeout: int) -> BytesIO:
        """Return the UTF-8 fixture body for the requested URL."""
        assert timeout == 30
        if url not in pages:
            pytest.fail(f"Unexpected index request for {url}")
        return BytesIO(pages[url].encode("utf-8"))

    mocker.patch.object(konflux_resolve.urllib.request, "urlopen", side_effect=open_url)
    return pages


@pytest.mark.parametrize(
    ("version", "constraint", "expected"),
    [
        ("3.0", "", True),
        ("1.2.3+cpu", ">=1.2,<2,!=1.2.4", True),
        ("1.2.4", ">=1.2,<2,!=1.2.4", False),
        ("1.20.0", "==1.2.*", False),
        ("1.2.9", "==1.2.*", True),
        ("1.3", "~=1.2.1", False),
        ("1.2.9", "~=1.2.1", True),
        ("2.0rc1", "<2.0", True),
        ("2.0.post1", "<=2.0", False),
        ("2.0", "(2.0.0)", True),
    ],
)
def test_version_satisfies(version: str, constraint: str, expected: bool) -> None:
    """Apply combined, wildcard, and compatible-release constraints."""
    assert konflux_resolve.version_satisfies(version, constraint) is expected


@pytest.mark.parametrize(
    ("version", "constraint", "error"),
    [
        ("invalid", ">=1", "Cannot parse version"),
        ("1.0", "^1.0", "Unknown version operator"),
    ],
)
def test_version_satisfies_rejects_unsupported_input(
    version: str, constraint: str, error: str
) -> None:
    """Raise a diagnostic for an unsupported version or operator."""
    with pytest.raises(ValueError, match=error):
        konflux_resolve.version_satisfies(version, constraint)


def test_parse_direct_dependencies(tmp_path: Path) -> None:
    """Normalize dependency names and discard extras and markers."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "[project]\n"
        'dependencies = ["Core_Pkg[cli]>=1.0; python_version >= \'3.12\'", "Other.Pkg"]\n',
        encoding="utf-8",
    )

    assert konflux_resolve.parse_direct_deps(str(pyproject)) == [
        ("core-pkg", ">=1.0"),
        ("other-pkg", ""),
    ]


@pytest.mark.parametrize(
    ("python_tag", "abi", "platform", "expected"),
    [
        ("py2.py3", "none", "any", True),
        ("cp312", "cp312", "linux_x86_64", True),
        ("cp310", "abi3", "manylinux_2_28_x86_64.manylinux2014_x86_64", True),
        ("cp310", "cp310", "linux_x86_64", False),
        ("cp313", "abi3", "linux_x86_64", False),
        ("cp312", "cp312", "manylinux2014_aarch64", False),
    ],
)
def test_wheel_compatibility(
    python_tag: str, abi: str, platform: str, expected: bool
) -> None:
    """Match the target Python ABI and architecture, including stable ABI wheels."""
    assert (
        konflux_resolve.is_wheel_compatible(
            python_tag, platform, "3.12", ["linux_x86_64"], abi_tag=abi
        )
        is expected
    )


def test_rhoai_selects_and_caches_compatible_wheels(
    index_pages: dict[str, str],
) -> None:
    """Pick the latest compatible wheel and reuse the normalized package cache."""
    wheel = "demo_pkg-2.0-cp310-abi3-manylinux2014_x86_64.whl"
    index_pages[RHOAI_INDEX] = '<a href="demo-pkg/">Demo_Pkg</a>'
    index_pages[f"{RHOAI_INDEX}demo-pkg/"] = package_page(
        ("demo_pkg-4.0-cp312-cp312-manylinux2014_aarch64.whl", WHEEL_HASH),
        ("demo_pkg-3.0.tar.gz", SDIST_HASH),
        (wheel, RHOAI_HASH),
        ("demo_pkg-1.0-py3-none-any.whl", WHEEL_HASH),
    )
    rhoai = konflux_resolve.RhoaiIndex(RHOAI_INDEX.rstrip("/"), "3.12", ["x86_64"])
    rhoai.load()

    assert rhoai.find_best("demo-pkg", ">=1") == {
        "version": "2.0",
        "platforms": {"linux_x86_64": (wheel, RHOAI_HASH)},
    }
    index_pages.clear()
    assert rhoai.find_best("DEMO.PKG", "==1.0") == {
        "version": "1.0",
        "platforms": {"any": ("demo_pkg-1.0-py3-none-any.whl", WHEEL_HASH)},
    }
    assert rhoai.find_best("demo-pkg", ">=3") is None
    assert rhoai.find_best("unlisted", "") is None


def test_pypi_filters_requires_dist_and_caches_metadata(
    index_pages: dict[str, str],
) -> None:
    """Include active Linux dependencies and omit extra or inactive requirements."""
    index_pages["https://pypi.org/pypi/demo-pkg/1.0/json"] = json.dumps(
        {
            "info": {
                "requires_dist": [
                    "Base_Dep (>=1)",
                    "Linux_Dep; sys_platform == 'linux' and '3.11' < python_version",
                    "Python_Or_Linux; os_name == 'nt' or implementation_name == 'cpython'",
                    "Windows_Dep; sys_platform == 'win32'",
                    "Extra_Dep; extra == 'cli'",
                ]
            }
        }
    )
    pypi = konflux_resolve.PypiClient("3.12", ["x86_64"])
    expected = [("base-dep", "(>=1)"), ("linux-dep", ""), ("python-or-linux", "")]

    assert pypi.get_requires_dist("demo-pkg", "1.0") == expected
    index_pages.clear()
    assert pypi.get_requires_dist("Demo_Pkg", "1.0") == expected


def test_pypi_retries_index_errors(mocker: MockerFixture) -> None:
    """Report exhausted retries and preserve the underlying fetch error."""
    failure = OSError("index unavailable")
    fetch = mocker.patch.object(
        konflux_resolve.urllib.request, "urlopen", side_effect=failure
    )
    sleep = mocker.patch.object(konflux_resolve.time, "sleep")
    pypi = konflux_resolve.PypiClient("3.12", ["x86_64"])

    with pytest.raises(RuntimeError, match="after 3 attempts") as caught:
        pypi.get_package_info("demo-pkg")

    assert caught.value.__cause__ is failure
    assert (
        fetch.call_args_list == [mocker.call(f"{PYPI_INDEX}demo-pkg/", timeout=30)] * 3
    )
    assert sleep.call_args_list[:2] == [mocker.call(1), mocker.call(2)]


def test_resolver_reselects_package_after_transitive_constraint(
    index_pages: dict[str, str],
) -> None:
    """Fall back to a compatible PyPI release after a RHOAI pin conflicts."""
    index_pages.update(
        {
            RHOAI_INDEX: '<a href="shared-dep/">shared-dep</a>',
            f"{RHOAI_INDEX}shared-dep/": package_page(
                ("shared_dep-1.0-py3-none-any.whl", RHOAI_HASH)
            ),
            f"{PYPI_INDEX}app/": package_page(("app-1.0.tar.gz", SDIST_HASH)),
            f"{PYPI_INDEX}shared-dep/": package_page(
                ("shared_dep-2.0.tar.gz", SDIST_HASH)
            ),
            "https://pypi.org/pypi/shared-dep/1.0/json": '{"info": {}}',
            "https://pypi.org/pypi/shared-dep/2.0/json": '{"info": {}}',
            "https://pypi.org/pypi/app/1.0/json": json.dumps(
                {"info": {"requires_dist": ["Shared_Dep>=2"]}}
            ),
        }
    )
    rhoai = konflux_resolve.RhoaiIndex(RHOAI_INDEX, "3.12", ["x86_64"])
    rhoai.load()
    pypi = konflux_resolve.PypiClient("3.12", ["x86_64"])
    resolver = konflux_resolve.Resolver(rhoai, pypi)

    resolved = resolver.resolve([("Shared.Dep", ""), ("app", "==1.0")])

    assert set(resolved) == {"shared-dep", "app"}
    assert resolved["shared-dep"] == {
        "version": "2.0",
        "source": "pypi",
        "has_sdist": True,
        "sdist_hashes": [SDIST_HASH],
        "wheel_hashes": [],
        "wheel_files": [],
    }
    assert resolver.fallback_reasons == {
        "app": "not in RHOAI index",
        "shared-dep": "RHOAI version 1.0 conflicts with constraint >=2",
    }


def test_missing_hash_preserves_existing_requirements(tmp_path: Path) -> None:
    """Validate hashes before overwriting a requirements file."""
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("existing requirements\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match=r"No hashes collected for demo==1\.0"):
        konflux_resolve.write_hashed_requirements(
            {"demo": {"version": "1.0", "wheel_files": ["demo-1.0-py3-none-any.whl"]}},
            str(requirements),
            PYPI_INDEX,
        )

    assert requirements.read_text(encoding="utf-8") == "existing requirements\n"


@pytest.fixture
def konflux_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a temporary profile and pipeline for invoking the CLI entry point."""
    config_dir = tmp_path / ".konflux"
    config_dir.mkdir()
    (config_dir / "profiles.toml").write_text(
        '[common]\npython_version = "3.11"\nplatforms = ["x86_64"]\n'
        'bootstrap_packages = ["Build.Wheel"]\n'
        '[profiles.cpu]\npython_version = "3.12"\noutput_suffix = ".cpu"\n'
        f'rhoai_index_url = "{RHOAI_INDEX}"\n'
        'tekton_files = ["pipeline.yaml", "absent.yaml"]\n',
        encoding="utf-8",
    )
    (config_dir / "pypi_wheel_only.txt").write_text(
        "# Prefer a wheel for this package\n\n  Wheel.Only\n", encoding="utf-8"
    )
    (tmp_path / "pipeline.yaml").write_text(
        'config:\n  "packages": "old-package"\n  "unrelated": "preserved"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["konflux_resolve.py", "--profile", "cpu"])
    return config_dir


def test_main_writes_requirements_and_patches_pipeline(
    konflux_project: Path, index_pages: dict[str, str], mocker: MockerFixture
) -> None:
    """Resolve from fixture indexes and publish the matching Hermeto inputs."""
    (konflux_project / "requirements.overrides.cpu.txt").touch()
    index_pages.update(
        {
            RHOAI_INDEX: '<a href="rhoai-wheel/">rhoai-wheel</a>',
            f"{RHOAI_INDEX}rhoai-wheel/": package_page(
                ("rhoai_wheel-1.0-py3-none-any.whl", RHOAI_HASH)
            ),
            f"{PYPI_INDEX}source-pkg/": package_page(
                ("source_pkg-2.0.tar.gz", SDIST_HASH),
                ("source_pkg-2.0.zip", SDIST_HASH),
            ),
            f"{PYPI_INDEX}wheel-only/": package_page(
                ("wheel_only-3.0.tar.gz", ""),
                ("wheel_only-3.0-py3-none-any.whl", WHEEL_HASH),
            ),
            f"{PYPI_INDEX}fallback/": package_page(
                ("fallback-4.0-py3-none-any.whl", WHEEL_HASH)
            ),
        }
    )

    def run_command(
        args: list[str],
        *,
        check: bool,
        capture_output: bool = False,
        text: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Supply resolved pins and write the build tool's fixture output."""
        assert check
        if args[0] == "pybuild-deps":
            assert Path(args[-1]).read_text(encoding="utf-8") == "source-pkg==2.0\n"
            Path(args[2].removeprefix("--output-file=")).write_text(
                "# build dependencies\n"
                f"Rhoai_Wheel==1.0 \\\n    --hash=sha256:{RHOAI_HASH}\n"
                "Build_Wheel==5.0\n"
                "compiler==6.0\n",
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(args, 0, "")

        assert capture_output
        assert text
        pip_index = args.index("pip")
        assert args[pip_index : pip_index + 3] == ["pip", "compile", "pyproject.toml"]
        assert args[args.index("--python-version") + 1] == "3.12"
        assert args[-2:] == ["--override", ".konflux/requirements.overrides.cpu.txt"]
        return subprocess.CompletedProcess(
            args,
            0,
            "# compiled requirements\n"
            f"--index-url {RHOAI_INDEX}\n"
            f"Rhoai_Wheel==1.0\n    # from {RHOAI_INDEX}\n"
            f"source-pkg==2.0\n    # from {PYPI_INDEX}\n"
            "wheel-only==3.0\nfallback==4.0\n",
        )

    run = mocker.patch.object(
        konflux_resolve.subprocess, "run", side_effect=run_command
    )

    konflux_resolve.main()

    assert run.call_count == 2
    expected_files = {
        "requirements.hashes.wheel.cpu.txt": (
            f"--index-url {RHOAI_INDEX}\nrhoai-wheel==1.0 \\\n"
            f"    --hash=sha256:{RHOAI_HASH}\n"
        ),
        "requirements.hashes.source.cpu.txt": (
            "--index-url https://pypi.org/simple\nsource-pkg==2.0 \\\n"
            f"    --hash=sha256:{SDIST_HASH}\n"
        ),
        "requirements.hashes.wheel.pypi.cpu.txt": (
            "--index-url https://pypi.org/simple\nfallback==4.0 \\\n"
            f"    --hash=sha256:{WHEEL_HASH}\nwheel-only==3.0 \\\n"
            f"    --hash=sha256:{WHEEL_HASH}\n"
        ),
        "requirements-build.cpu.txt": "# build dependencies\ncompiler==6.0\n",
    }
    for filename, expected in expected_files.items():
        assert (konflux_project / filename).read_text(encoding="utf-8") == expected
    assert not (konflux_project / "_tmp_sdist_list.cpu.txt").exists()
    assert (konflux_project.parent / "pipeline.yaml").read_text(encoding="utf-8") == (
        'config:\n  "packages": "build-wheel,fallback,rhoai-wheel,wheel-only"\n'
        '  "unrelated": "preserved"\n'
    )


def test_main_skips_build_compilation_without_source_packages(
    konflux_project: Path, index_pages: dict[str, str], mocker: MockerFixture
) -> None:
    """Write a build requirements placeholder when no source packages resolve."""
    index_pages[RHOAI_INDEX] = ""
    compile_pins = mocker.patch.object(
        konflux_resolve.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], 0, stdout=""),
    )

    konflux_resolve.main()

    compile_pins.assert_called_once()
    assert (konflux_project / "requirements-build.cpu.txt").read_text(
        encoding="utf-8"
    ) == "# No sdist packages — no build dependencies needed.\n"


def test_main_removes_temporary_pins_when_build_compilation_fails(
    konflux_project: Path,
    index_pages: dict[str, str],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Clean up the source pins after a build dependency resolution error."""
    index_pages[RHOAI_INDEX] = ""
    index_pages[f"{PYPI_INDEX}demo/"] = package_page(("demo-1.0.tar.gz", SDIST_HASH))
    mocker.patch.object(
        konflux_resolve.subprocess,
        "run",
        side_effect=[
            subprocess.CompletedProcess([], 0, stdout="demo==1.0\n"),
            subprocess.CalledProcessError(1, ["pybuild-deps"], stderr="build failure"),
        ],
    )

    with pytest.raises(SystemExit) as caught:
        konflux_resolve.main()

    assert caught.value.code == 1
    assert capsys.readouterr().out == "Failed:\nbuild failure\n"
    assert not (konflux_project / "_tmp_sdist_list.cpu.txt").exists()


def test_uv_resolve_reports_compilation_error(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report the compiler's diagnostic and exit with status one."""
    mocker.patch.object(
        konflux_resolve.subprocess,
        "run",
        side_effect=subprocess.CalledProcessError(
            1, ["uv"], stderr="unresolvable pins"
        ),
    )

    with pytest.raises(SystemExit) as caught:
        konflux_resolve.uv_resolve("3.12", RHOAI_INDEX, ".cpu")

    assert caught.value.code == 1
    assert capsys.readouterr().out == "Failed:\nunresolvable pins\n"
