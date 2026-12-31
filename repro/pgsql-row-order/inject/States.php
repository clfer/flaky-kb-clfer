<?php
// Each table in one of three states before the test body: "-" never analyzed, "e" analyzed while empty (between TRUNCATE and INSERT), "f" analyzed after the insert.
use PHPUnit\Framework\Attributes\DataProvider;

trait StatesTrait
{
    public static function states(): iterable
    {
        $n = count(static::TABLES);
        for ($i = 0; $i < 3 ** $n; $i++) {
            $s = strtr(str_pad(base_convert((string)$i, 10, 3), $n, '0', STR_PAD_LEFT), ['0' => '-', '1' => 'e', '2' => 'f']);
            foreach (explode('|', getenv('INJ_SQLS') ?: 'ANALYZE') as $sql) {
                yield "$sql/$s" => [$sql, $s];
            }
        }
    }

    #[DataProvider('states')]
    public function testStates(string $sql, string $s): void
    {
        $p = InjectLogger::pdo();
        $p->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
        foreach (static::TABLES as $t) {
            $p->exec("SELECT pg_clear_attribute_stats('public', '$t', a.attname, false) FROM pg_attribute a WHERE a.attrelid = '\"$t\"'::regclass AND a.attnum > 0");
            $p->exec("CREATE TEMP TABLE \"copy_$t\" AS SELECT * FROM \"$t\"");
        }
        $p->exec('TRUNCATE "' . implode('","', static::TABLES) . '" CASCADE');
        foreach (static::TABLES as $i => $t) {
            if ($s[$i] === 'e') {
                $p->exec("$sql \"$t\"");
            }
        }
        foreach (static::TABLES as $i => $t) {
            $p->exec("INSERT INTO \"$t\" SELECT * FROM \"copy_$t\"");
            $p->exec("DROP TABLE \"copy_$t\"");
        }
        foreach (static::TABLES as $i => $t) {
            if ($s[$i] === 'f') {
                $p->exec("$sql \"$t\"");
            }
        }
        $this->{static::METHOD}();
    }
}
