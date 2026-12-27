#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Fedora may backport cfg80211 API changes. Inspect both callback declarations.
set -euo pipefail

awk '
    BEGIN { RS = ";" }
    {
        gsub(/[[:space:]]/, "")
        if ($0 ~ /\(\*mgmt_tx\)\(/) tx = $0
        if ($0 ~ /\(\*remain_on_channel\)\(/) remain = $0
    }
    END {
        if (tx ~ /,u64\*cookie\)/ && remain ~ /,u64\*cookie,/) print "pointer"
        else if (tx ~ /,u64cookie\)/ && remain ~ /,u64cookie,/) print "value"
        else {
            print "Unsupported cfg80211 callback declarations" > "/dev/stderr"
            exit 1
        }
    }
' "${1:?Expected the target kernel cfg80211.h}"
