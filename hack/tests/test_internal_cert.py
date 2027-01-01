"""The cluster leaf is issued by hand, so nothing renders it. These checks pin the two names it has
to carry: the zone every route serves, and the old one the wildcard redirect still answers."""

import os
import pathlib
import re
import subprocess

REPO = pathlib.Path(__file__).resolve().parents[2]


def san_line():
    text = (REPO / "hack/internal-cert.sh").read_text()
    match = re.search(r'^SAN="([^"]+)"', text, re.MULTILINE)
    assert match, "the SAN list is one line the script passes to openssl"
    return match.group(1).split(",")


def test_the_leaf_covers_both_internal_wildcards():
    san = san_line()
    assert "DNS:*.kub.internal" in san
    assert "DNS:*.kub.local" in san, "the redirect answers old names over TLS during the soak"


def test_the_leaf_keeps_the_names_the_script_already_serves():
    san = san_line()
    assert "DNS:*.app.local" in san
    assert "DNS:localhost" in san
    assert "IP:127.0.0.1" in san


def test_the_help_text_no_longer_claims_a_single_zone():
    text = (REPO / "hack/internal-cert.sh").read_text()
    header = text.split("set -euo pipefail", 1)[0]
    assert "kub.internal" in header


def test_a_host_leaf_can_carry_a_second_name(tmp_path):
    """`--alt` adds a DNS name beside the host's own, for a service that answers two."""
    env = dict(os.environ, HOME=str(tmp_path))
    subprocess.run(
        ["bash", str(REPO / "hack/internal-cert.sh")],
        env=env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "bash",
            str(REPO / "hack/internal-cert.sh"),
            "--host",
            "panel.example.kub.local",
            "--alt",
            "pi.hole",
        ],
        env=env,
        check=True,
        capture_output=True,
    )
    pem = tmp_path / ".config/secrets/kub-local/panel.example.kub.local.pem"
    san = subprocess.run(
        ["openssl", "x509", "-in", str(pem), "-noout", "-ext", "subjectAltName"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "DNS:panel.example.kub.local" in san
    assert "DNS:pi.hole" in san


def test_a_name_the_leaf_cannot_carry_is_refused(tmp_path):
    """A name with a comma or a space would rewrite the extension file, not name a host."""
    env = dict(os.environ, HOME=str(tmp_path))
    for bad in ("pi.hole,IP:10.0.0.1", "two words"):
        result = subprocess.run(
            [
                "bash",
                str(REPO / "hack/internal-cert.sh"),
                "--host",
                "panel.example.kub.local",
                "--alt",
                bad,
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2, result.stderr
        assert "not a name" in result.stderr
    assert not (tmp_path / ".config/secrets/kub-local/panel.example.kub.local.pem").exists()


def test_alt_without_host_is_refused(tmp_path):
    """Only a host leaf takes a second name; the cluster leaf is not one."""
    result = subprocess.run(
        ["bash", str(REPO / "hack/internal-cert.sh"), "--alt", "pi.hole"],
        env=dict(os.environ, HOME=str(tmp_path)),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "--alt needs --host" in result.stderr


def run_with_secret_type(tmp_path, secret_type):
    """Run the script against a stub kubectl answering one Secret type (None: no Secret)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kubectl = bin_dir / "kubectl"
    if secret_type is None:
        kubectl.write_text("#!/bin/sh\nexit 1\n")
    else:
        kubectl.write_text(
            '#!/bin/sh\ncase "$*" in *jsonpath*) printf "%s" "' + secret_type + '" ;; esac\n'
        )
    kubectl.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", HOME=str(tmp_path))
    result = subprocess.run(
        ["bash", str(REPO / "hack/internal-cert.sh"), "--out", str(tmp_path / "certs")],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_a_tls_secret_is_patched_in_place(tmp_path):
    """A healthy `kubernetes.io/tls` Secret must not be deleted: apply its data instead."""
    out = run_with_secret_type(tmp_path, "kubernetes.io/tls")
    assert "--dry-run=client -o yaml | kubectl apply -f -" in out
    assert "delete secret local-cert" not in out, "deleting it opens a window with no certificate"


def test_an_opaque_secret_keeps_delete_then_create(tmp_path):
    """`Opaque` to `kubernetes.io/tls` is a type change, and a Secret's type is immutable."""
    out = run_with_secret_type(tmp_path, "Opaque")
    assert "delete secret local-cert --ignore-not-found" in out
    assert "--dry-run=client" not in out


def test_an_absent_secret_is_created(tmp_path):
    out = run_with_secret_type(tmp_path, None)
    assert "create secret tls local-cert" in out
