FROM registry.fedoraproject.org/fedora:45@sha256:024ca3174951235b039b6103d7d99011f65d740c0d641645f76ce16056c76fa8

RUN dnf -y --setopt=install_weak_deps=False install \
        curl distribution-gpg-keys rpm mock python3-rpm rpm-build xz zstd \
        akmods kmod kmodtool gcc make elfutils-libelf-devel patch gzip openssl && \
    dnf clean all && \
    test ! -e /etc/pki/akmods/private/private_key.priv && \
    test ! -e /etc/pki/akmods/certs/public_key.der
