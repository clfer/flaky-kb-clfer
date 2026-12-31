<?php
require_once __DIR__ . '/Sweep.php';
require_once __DIR__ . '/States.php';
class SwFormatTest extends \Cake\Test\TestCase\ORM\Query\SelectQueryTest
{
    use SweepTrait, StatesTrait;
    const METHOD = 'testFormatResultsBelongsToMany';
    const TABLES = ['articles','tags','articles_tags'];
}
