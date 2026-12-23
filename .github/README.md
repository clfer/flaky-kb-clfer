# flaky-kb-clfer

Flaky tests of open-source PHP projects hosted on GitHub: which ones fail, why, and how they were fixed upstream.

**[See the candidates](https://clfer.github.io/flaky-kb-clfer/)**: the failures found so far, grouped by cause and rebuilt
from the scans in this repository.

This is an *analysis* repository. How flaky tests are found, fixed and reviewed is described in the method it uses,
[flaky-kb](https://github.com/clfer/flaky-kb). The work is done by [Claude Code](https://claude.com/claude-code) sessions,
directed by a person.

## Projects
Among them: Symfony, Symfony UX, MakerBundle, Laravel, Livewire, Guzzle, PhpSpreadsheet and phpMyAdmin. The full list, with
branches and forks, is in [KNOWLEDGE.md](../KNOWLEDGE.md#stacks).

Each fix is prepared in a fork and proposed to the project as a pull request.

## Where to look
| Path | What |
|---|---|
| [KNOWLEDGE.md](../KNOWLEDGE.md) | Settings of this analysis, and where everything is |
| [targets/](../targets) | One directory per project: contribution checklist, known patterns, finished fixes, lessons |
| [flaky-scan/](../flaky-scan) | The scanner, and one directory of results per scan |
| [repro/](../repro) | Investigation notes, one directory per flaky test |

In `targets/<project>/`, a file exists only when it has content. For an example, see Symfony's
[patterns](../targets/symfony/PATTERNS.md) and [finished fixes](../targets/symfony/FIXES.md).

## Method files
The files listed in [METHOD-PATHS](../METHOD-PATHS) come from [flaky-kb](https://github.com/clfer/flaky-kb) and are edited
there only. Everything else belongs to this analysis.

The same method is used for Drupal in [flaky-kb-drupal](https://github.com/clfer/flaky-kb-drupal).
