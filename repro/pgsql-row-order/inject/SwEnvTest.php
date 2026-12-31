<?php
require_once __DIR__ . '/Sweep.php';
require_once __DIR__ . '/States.php';
class SwEnvTest extends \Cake\Test\TestCase\ORM\Behavior\TranslateBehaviorEavTest
{
    use SweepTrait, StatesTrait;
    const METHOD = 'testFindSingleLocaleAssociatedEnv';
    const TABLES = ['articles','comments','i18n'];
}
