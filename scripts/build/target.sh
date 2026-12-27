# SPDX-License-Identifier: GPL-2.0-or-later
valid_kernel() {
    [[ $1 =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?-[0-9]+(\.[0-9]+)*\.fc45\.x86_64$ ]]
}
