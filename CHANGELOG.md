# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `meller sync`: downloads the store's sunglasses into a local SQLite database, with size, shape,
  colours, lens category, polarization, price and stock. It stops at the first refusal with exit
  code 3 and keeps what it fetched.
- Project skeleton: `meller --version`, one test and the dev-standards baseline (CI, pre-commit,
  Dependabot).
