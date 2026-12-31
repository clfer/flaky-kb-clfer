<?php
require_once __DIR__ . '/Sweep.php';
require_once __DIR__ . '/States.php';
class SwChainTest extends \Cake\Test\TestCase\ORM\Query\QueryRegressionTest
{
    use SweepTrait, StatesTrait;
    const METHOD = 'testAssociationChainOrder';
    const TABLES = ['articles','authors','articles_tags'];
}
