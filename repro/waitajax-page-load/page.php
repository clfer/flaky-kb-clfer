<?php $s=isset($_GET['saved']); $i=(int)($_GET['i']??0); $ms=(int)($_GET['ms']??0); ?>
<!doctype html><title>t</title><body><div class="alert-success"><?=$s?'new':'old'?></div>
<button id="go" onclick="setTimeout(()=>{location.href='page.php?saved=1&i=<?=$i?>'},<?=$ms?>)">go</button>
