# Copyright 2026 RegicideOS Team
# Distributed under the terms of the MIT License

EAPI=8

inherit cargo systemd git-r3

DESCRIPTION="Code-mode agent harness with a sandboxed Monty runtime"
HOMEPAGE="https://github.com/awdemos/regicideos-code"

EGIT_REPO_URI="https://github.com/awdemos/regicideos-code.git"
EGIT_COMMIT="0d4ec74223b93f026a011cb9286c07669d4549db"
S="${WORKDIR}/${P}"

LICENSE="MIT"
SLOT="0"
KEYWORDS=""
IUSE="systemd"

RDEPEND="
	>=virtual/rust-1.99.0
	systemd? ( sys-apps/systemd )
"
BDEPEND="
	>=virtual/rust-1.99.0
	>=virtual/pkgconfig-2
"
DEPEND="${RDEPEND}"

src_unpack() {
	git-r3_src_unpack
}

src_compile() {
	cargo build --release --locked --workspace || die "cargo build failed"
}

src_test() {
	cargo test --workspace --locked || die "cargo test failed"
}

src_install() {
	dobin target/release/regicideos
	dodoc README.md DESIGN.md
	if use systemd; then
		systemd_dounit packaging/systemd/regicideos-cloud.service
		insinto /etc/regicideos
		newins packaging/config/cloud.env.example cloud.env
	fi
	diropts -m0750
	dodir /var/lib/regicideos
}

pkg_preinst() {
	enewgroup regicideos
	enewuser regicideos -1 -1 /var/lib/regicideos regicideos
}

pkg_postinst() {
	chown -R regicideos:regicideos /var/lib/regicideos
	elog "The CLI is installed as /usr/bin/regicideos."
	elog "Cloud service is optional and is not enabled by default."
	elog "Set CODE_TRUSTED_SECRET in /etc/regicideos/cloud.env before enabling it."
}
