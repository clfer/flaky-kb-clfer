<?php
require $argv[1].'/vendor/autoload.php';
use Facebook\WebDriver\Remote\{RemoteWebDriver,DesiredCapabilities};
use Facebook\WebDriver\Chrome\ChromeOptions;
$o=new ChromeOptions();$o->addArguments(['--headless=new','--no-sandbox']);$c=DesiredCapabilities::chrome();$c->setCapability(ChromeOptions::CAPABILITY_W3C,$o);
$d=RemoteWebDriver::create('http://127.0.0.1:9515',$c);
$u='http://127.0.0.1:8000/robots.txt'; $s=[];
try{ $end=microtime(true)+45;$i=0;
 while(microtime(true)<$end){$i++;$ms=mt_rand(0,30);$d->get("$u?$i");
  $d->executeScript("window.old=1;setTimeout(()=>{location.href='$u?n$i';},$ms)");$r='ok';$t=microtime(true);
  for($k=0;$k<400;$k++){try{if($d->executeAsyncScript('/*Q'.$i.'*/arguments[0](window.old||0);')===0)break;}catch(\Throwable $x){$r=(new ReflectionClass($x))->getShortName().': '.substr(strtok($x->getMessage(),"\n"),0,100);printf("hit i=%d ms=%d call=%d %.3fs\n",$i,$ms,$k,microtime(true)-$t);break;}}
  $s[$r]=($s[$r]??0)+1;}
 echo $i,' ',json_encode($s),"\n";
}finally{$d->quit();}
