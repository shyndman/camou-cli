# Changelog

## [0.8.0](https://github.com/shyndman/camou-cli/compare/v0.7.0...v0.8.0) (2026-12-26)


### Features

* add 24-bit Rich color formatting for Snapshots and Snapshot Diffs ([8185ea4](https://github.com/shyndman/camou-cli/commit/8185ea40442e7f9b65a6ac7ffc893570d0ccadda))
* add camou bind shell helper and remove engine shorthands ([52016ca](https://github.com/shyndman/camou-cli/commit/52016ca41d610c50f1a24a03c9a36b35e05d4c9a))


### Bug Fixes

* address code review findings on camou bind ([e9b357d](https://github.com/shyndman/camou-cli/commit/e9b357d48d789590064aa80577dd190a01583194))


### Refactoring

* emit shell alias from camou bind for tab completions ([206f090](https://github.com/shyndman/camou-cli/commit/206f0904a56875db3ad129ef749ba441434d5bde))
* split rendering package and address code review findings ([4080cf9](https://github.com/shyndman/camou-cli/commit/4080cf9ecf1076ba55367e68164c7eca0e00ede8))

## [0.7.0](https://github.com/shyndman/camoufox-cli/compare/v0.6.0...v0.7.0) (2026-12-25)


### Features

* migrate to camoucat and add camouwolf engine support ([d33cba3](https://github.com/shyndman/camoufox-cli/commit/d33cba33b4ef3dcfa186c95d89827279af2d11f4))


### Bug Fixes

* address code-review findings for engine CLI and install ([8f9a32e](https://github.com/shyndman/camoufox-cli/commit/8f9a32e0d3b79af690105194922beba856b6ebc7))


### Refactoring

* add Browser-launcher seam and fake Browser adapter ([#32](https://github.com/shyndman/camoufox-cli/issues/32)) ([d281d5b](https://github.com/shyndman/camoufox-cli/commit/d281d5b8bfc2e4afd55616d499f868f6c201e9f5))
* address code review findings on layering, typing, and seams ([cfa4611](https://github.com/shyndman/camoufox-cli/commit/cfa4611a65ee9422e70c28657fce827ff1023a02))
* **browser:** hold entered AsyncCamoufox via AsyncExitStack ([#32](https://github.com/shyndman/camoufox-cli/issues/32)) ([20fc591](https://github.com/shyndman/camoufox-cli/commit/20fc591f858ef333b46a06dd4b76e637a9764e2a))
* consolidate select/type commands and group help panels ([ae66de7](https://github.com/shyndman/camoufox-cli/commit/ae66de7a5a143375f71a38fa75b11681c80034f5))
* consolidate Tab observation, snapshots, and refs into one deep module ([#35](https://github.com/shyndman/camoufox-cli/issues/35)) ([ac14ec0](https://github.com/shyndman/camoufox-cli/commit/ac14ec0c845261a247f9d4606e6c55226838ceaf))
* deepen protocol, browser, and sessions into subpackages ([821f398](https://github.com/shyndman/camoufox-cli/commit/821f3987300491f296ef813bb635d4ee926be70e))
* rename close to quit and close-tab to close ([17c34cc](https://github.com/shyndman/camoufox-cli/commit/17c34cc11f7ac58be2a5f7e55c24ea3f5654c432))
* rename project from camoufox-cli to camou-cli ([67cd633](https://github.com/shyndman/camoufox-cli/commit/67cd63379cc1ac4b3abe1c2a8d6c34a5fe0cebcb))
* tighten subpackage barrels, exhaustive dispatch, and test typing ([c414c22](https://github.com/shyndman/camoufox-cli/commit/c414c22af98ee45861304b47cfad0b9de8de21c1))


### Documentation

* add field and module doc comments from PR [#42](https://github.com/shyndman/camoufox-cli/issues/42) review ([1c072dc](https://github.com/shyndman/camoufox-cli/commit/1c072dcd3ea6b7bfb014de558e1523caa1d6e662))
* **agents:** updated agent issue guidance and commit conventions ([99095f3](https://github.com/shyndman/camoufox-cli/commit/99095f3188409ff35486d2a0b24ad0ac3dc436a4))
* **camoufox-cli:** removed the snapshot reference guide ([964ba7a](https://github.com/shyndman/camoufox-cli/commit/964ba7aed94451cdb8990519404f784de08996a0))
