<?php
// Very short pauses: how many requests are sent about 1 s late?
require $argv[1].'/vendor/autoload.php';
use Symfony\Component\HttpClient\NativeHttpClient;
$c = new NativeHttpClient(); $n=(int)$argv[2]; $late=[]; 
for ($i=0;$i<$n;++$i) {
  $p = (1 + $i % 60) / 1e6;
  $r = $c->request('GET','http://127.0.0.1:8099/'); $r->getInfo('pause_handler')($p);
  $t=hrtime(true); $r->getStatusCode(); $d=(hrtime(true)-$t)/1e9;
  if ($d>0.5) $late[]=sprintf('%dus:%.3fs',$i%60+1,$d);
  $r->getContent(false);
}
printf("%d requests, %d sent late: %s\n",$n,count($late),implode(' ',array_slice($late,0,12)));
