<?php
require_once __DIR__ . '/Sweep.php';
require_once __DIR__ . '/States.php';
class SwUnionTest extends \Cake\Test\TestCase\Database\Query\SelectQueryTest
{
    use SweepTrait, StatesTrait;
    const METHOD = 'testUnion';
    const TABLES = ['articles','comments','authors'];
}
