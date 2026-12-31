<?php
// Injection: does what autovacuum does (INJ_SQL, from another session) once INJ_AFTER queries of the test have run.
// INJ_AFTER=0: right after the fixtures are loaded. INJ_TABLES: comma-separated, or empty for none.
require getcwd() . '/tests/bootstrap.php';

use Cake\Core\Configure;
use Cake\Datasource\ConnectionManager;
use Cake\TestSuite\Fixture\TruncateStrategy;

class InjectLogger extends \Psr\Log\AbstractLogger
{
    public static int $left = -1;

    public function log($level, string|\Stringable $message, array $context = []): void
    {
        if (self::$left > 0 && --self::$left === 0) {
            self::fire();
        }
    }

    public static function pdo(): PDO
    {
        static $pdo = null;
        $u = parse_url(getenv('DB_URL'));

        return $pdo ??= new PDO("pgsql:host={$u['host']};port={$u['port']};dbname=" . trim($u['path'], '/'), $u['user'], $u['pass']);
    }

    public static function fire(): void
    {
        self::$left = -1;
        $pdo = self::pdo();
        foreach (array_filter(explode(',', (string)getenv('INJ_TABLES'))) as $t) {
            $pdo->exec((getenv('INJ_SQL') ?: 'ANALYZE') . ' "' . $t . '"');
        }
    }
}

class InjectStrategy extends TruncateStrategy
{
    public function setupTest(array $fixtureNames): void
    {
        parent::setupTest($fixtureNames);
        if (getenv('INJ_ALL') && $fixtureNames) {
            // every second table (2), or all (1), analyzed
            $t = [];
            foreach (array_values($this->fixtures) as $i => $f) {
                if (getenv('INJ_ALL') === '1' || $i % 2 === (int)getenv('INJ_ALL') - 2) {
                    $t[] = $f->sourceName();
                }
            }
            putenv('INJ_TABLES=' . implode(',', $t));
            InjectLogger::fire();
        }
        $n = (int)getenv('INJ_AFTER');
        InjectLogger::$left = $n;
        if ($n === 0) {
            InjectLogger::fire();
        }
    }

    public function teardownTest(): void
    {
        InjectLogger::$left = -1;
        parent::teardownTest();
    }
}
Configure::write('TestSuite.fixtureStrategy', InjectStrategy::class);
if ((int)getenv('INJ_AFTER') > 0) {
    ConnectionManager::get('test')->getDriver()->setLogger(new InjectLogger());
}
