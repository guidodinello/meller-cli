# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- A product file in the sitemap that holds no products is an error and nothing is stored, instead
  of its pairs looking gone.
- A photo, collections, description or SKU missing from an answer no longer erases the stored one,
  nor the shape and measures read from the description.
- One product that cannot be read or saved no longer ends the sync, nor blocks the later ones.
  It is named with the reason, nothing of that answer is stored, and the rest are. A value of the
  wrong type no longer ends in a traceback or a database error, and a `url` or `tags` of the wrong
  type is no longer stored.
- A pair with no sizes is no longer counted as stored.
- A price that is not a whole number of cents is rejected, not stored 100 times too small.
- A sync that still lacks 90% or more of the pairs, after the broad searches or at the end, is
  recorded as failed, not complete, and makes no search model by model.
- A pair still in the sitemap under a title that is not sunglasses is no longer reported as gone.
- A pair that changed handle and title after a sync that did not reach it is no longer reported as
  gone.

### Added
- `meller sync`: downloads the store's sunglasses into a local SQLite database, with size, shape,
  colours, lens category, polarization, price and stock. It stops at the first refusal with exit
  code 3 and keeps what it fetched.
- Project skeleton: `meller --version`, one test and the dev-standards baseline (CI, pre-commit,
  Dependabot).

### Changed
- `meller sync` no longer reports a pair as gone while it cannot be certain: after at least 10
  pairs and 10% of the catalog leave at once (with a warning, for 3 days), or while a new pair
  without an id may be the same one. It names those pairs apart.
