<?php
// argv: cache 0/1, grant +client|tracking 0/1. Run with repro/saddex-relay-expired-members/with-redis.sh
require getcwd().'/vendor/autoload.php'; [$_,$cache,$extra]=$argv;
$r=new Predis\Client(['host'=>'127.0.0.1','password'=>'foobar','cache'=>(bool)$cache],['connections'=>'relay']);
$r->acl->setUser('testUser','reset','nopass','on',...($extra?['+client|tracking']:[]));
foreach(['auth'=>function()use($r){return $r->auth('testUser','');},'ftcreate'=>function()use($r){return $r->ftcreate('test',[new Predis\Command\Argument\Search\SchemaFields\TextField('foo')]);}] as $n=>$f){try{echo "$n: ",json_encode((string)$f()),"\n";}catch(Throwable $e){echo "$n threw ",get_class($e),': ',$e->getMessage(),"\n";}}
