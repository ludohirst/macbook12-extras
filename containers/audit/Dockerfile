FROM ghcr.io/zizmorcore/zizmor:1.33.1@sha256:ecd3ffe6158de1322e05a044ed43749bee12b1dccb7e1a7859bc6ac4b2a1c516 AS zizmor
FROM cgr.dev/chainguard/wolfi-base:latest@sha256:0832f44406b8c9adac5783a829e2cae1daa7a7f32f56e61135f13151995385fc

RUN apk --no-cache upgrade && apk --no-cache add git libgcc gitleaks
COPY --from=zizmor /usr/bin/zizmor /usr/bin/zizmor
RUN zizmor --version && gitleaks version
