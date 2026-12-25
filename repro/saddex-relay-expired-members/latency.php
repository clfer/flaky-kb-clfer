<?php
// time after SADDEX PX 100 at which SMEMBERS is first empty, polled every 2 ms
require getcwd().'/vendor/autoload.php';
[$_, $cache, $relay, $n] = $argv;
$c = new Predis\Client(['host'=>'127.0.0.1','password'=>'foobar','cache'=>(bool)$cache], $relay ? ['connections'=>'relay'] : []);
$raw = new Predis\Client(['host'=>'127.0.0.1','password'=>'foobar']);
$c->flushdb(); $lat=[]; $stale200=0; $directStale=0;
for ($i=0;$i<$n;$i++) {
  usleep(random_int(0,100000));
  $k='setkey'; $raw->del($k);
  usleep(5000);
  $c->saddex($k,['member1','member2'],'','px',100); $t=microtime(true); $c->smembers($k);
  $at200=null;
  while (true) { $e=(microtime(true)-$t)*1000; $r=$c->smembers($k);
    if ($at200===null && $e>=200) { $at200=count($r); if($at200){$stale200++; if(count($raw->smembers($k)))$directStale++;} }
    if (!$r || $e>1500) break; usleep(2000); }
  $lat[]=$e;
}
sort($lat); printf("cache=%s relay=%s n=%d min=%.0f median=%.0f p90=%.0f max=%.0f ms; stale at 200ms: %d (direct read also stale: %d)\n",$cache,$relay,$n,$lat[0],$lat[$n>>1],$lat[(int)($n*.9)],end($lat),$stale200,$directStale);
