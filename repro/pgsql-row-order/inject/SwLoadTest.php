<?php
require_once __DIR__ . '/Sweep.php';
require_once __DIR__ . '/States.php';
class SwLoadTest extends \Cake\Test\TestCase\ORM\TableTest
{
    use SweepTrait, StatesTrait;
    const METHOD = 'testLoadIntoMany';
    const TABLES = ['articles','authors','site_articles','tags','articles_tags'];
}
