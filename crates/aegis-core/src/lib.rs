//! Aegis core library.

#![forbid(unsafe_code)]

pub fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}
