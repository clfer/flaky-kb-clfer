<?php
// Runs one real test method many times in one process, with ANALYZE/VACUUM of a table subset fired after N of its queries.
use PHPUnit\Framework\Attributes\DataProvider;

trait SweepTrait
{
    public static function subsets(): iterable
    {
        $tables = static::TABLES;
        foreach (explode(',', getenv('INJ_POINTS') ?: '0') as $after) {
            foreach (explode('|', getenv('INJ_SQLS') ?: 'ANALYZE') as $sql) {
                for ($m = 0; $m < 2 ** count($tables); $m++) {
                    $s = [];
                    foreach ($tables as $i => $t) {
                        if ($m >> $i & 1) {
                            $s[] = $t;
                        }
                    }
                    yield "$after/$sql/" . (implode(',', $s) ?: '-') => [(int)$after, $sql, $s];
                }
            }
        }
    }

    #[DataProvider('subsets')]
    public function testSweep(int $after, string $sql, array $tables): void
    {
        putenv('INJ_SQL=' . $sql);
        putenv('INJ_TABLES=' . implode(',', $tables));
        if (getenv('INJ_CLEAR') !== '0') {
            foreach (static::TABLES as $t) {
                InjectLogger::pdo()->exec("SELECT pg_clear_relation_stats('public', '$t'), pg_clear_attribute_stats('public', '$t', a.attname, false) FROM pg_attribute a WHERE a.attrelid = '\"$t\"'::regclass AND a.attnum > 0");
            }
        }
        InjectLogger::$left = $after;
        if ($after === 0) {
            InjectLogger::fire();
        }
        $this->{static::METHOD}();
    }
}
