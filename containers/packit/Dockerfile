FROM registry.fedoraproject.org/fedora:45@sha256:024ca3174951235b039b6103d7d99011f65d740c0d641645f76ce16056c76fa8

RUN dnf -y upgrade ca-certificates && \
    dnf -y --setopt=install_weak_deps=False install packit git-core rpm-build kmodtool gawk && dnf clean all

# Fedora's certifi uses the system trust store. Check it before applying grype.yaml.
RUN python3 -I - <<'PY'
import certifi
import ssl

bundle = certifi.where()
if bundle != "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem":
    raise SystemExit("Expected Fedora's system CA bundle")
roots = ssl.create_default_context(cafile=bundle).get_ca_certs()
names = {value for root in roots for group in root["subject"] for key, value in group if key == "commonName"}
if not names or "emSign ECC Root CA - G3" in names:
    raise SystemExit("Cannot rule out GHSA-6q48-6c7w-9gw2 in the Packit image")
PY
