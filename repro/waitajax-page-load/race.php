<?php // race.php <async|sync|enabled|oldcheck|newcheck>: one page replacement 0-30 ms after the script/click, 50 s
require '/v/vendor/autoload.php';
use Facebook\WebDriver\Remote\{RemoteWebDriver,DesiredCapabilities};
use Facebook\WebDriver\Chrome\ChromeOptions; use Facebook\WebDriver\WebDriverBy; use Facebook\WebDriver\Exception as X;
$mode=$argv[1]; $o=new ChromeOptions();$o->addArguments(['--headless=new','--no-sandbox']);
$c=DesiredCapabilities::chrome();$c->setCapability(ChromeOptions::CAPABILITY_W3C,$o);
$d=RemoteWebDriver::create('http://127.0.0.1:4444/wd/hub',$c);
$cls=WebDriverBy::cssSelector('.alert-success'); $s=[]; $i=0; $u='http://127.0.0.1:8100/page.php'; $end=microtime(true)+50;
try { while(microtime(true)<$end){ $i++; $ms=mt_rand(0,30); $d->get("$u?i=$i&ms=$ms");
  $old=$d->findElement($cls); $r='ok'; $t=microtime(true);
  if($mode==='newcheck') $d->executeScript("document.querySelectorAll('.alert-success').forEach((alert) => alert.remove());");
  if(in_array($mode,['oldcheck','newcheck'])) $d->findElement(WebDriverBy::id('go'))->click();
  else $d->executeScript("window.old=1;setTimeout(()=>{location.href='$u?saved=1&i=$i';},$ms)");
  try { while(true){ if(microtime(true)-$t>10){$r='NO NEW PAGE';break;}
    if($mode==='async' && $d->executeAsyncScript('arguments[0](window.old||0);')===0) break;
    if($mode==='sync' && $d->executeScript('return window.old||0;')===0) break;
    if(in_array($mode,['enabled','oldcheck'])) { try{$old->isEnabled();}catch(X\StaleElementReferenceException){break;} }
    if($mode==='newcheck' && ($e=$d->findElements($cls))) { if($e[0]->getText()!=='new') $r='OLD MESSAGE'; break; }
  }} catch(Throwable $e){ $r=(new ReflectionClass($e))->getShortName().': '.strtok($e->getMessage(),"\n"); printf("hit i=%d ms=%d %.3fs\n",$i,$ms,microtime(true)-$t); }
  $s[$r]=($s[$r]??0)+1; } } finally { $d->quit(); }
echo "$mode $i ",json_encode($s,JSON_UNESCAPED_SLASHES),"\n";
