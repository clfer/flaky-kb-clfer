<?php
// Stand-in for https://api.voyageai.com/v1/embeddings that can refuse calls as Voyage does. For the repro only.
// MODE=none php -S 0.0.0.0:8080 provider.php ; MODE: none (answers all), query (refuses the query's model), all (refuses all).
$body = json_decode(file_get_contents('php://input'), true) ?: [];
$mode = getenv('MODE') ?: 'none';
$deny = $mode === 'all' || ($mode === 'query' && ($body['model'] ?? '') === 'voyage-4-lite');
error_log(sprintf('PROVIDER %d %s', $deny ? 429 : 200, json_encode(['input' => count((array) ($body['input'] ?? []))] + $body)));
header('Content-Type: application/json');
if ($deny) {
    http_response_code(429);
    echo json_encode(['detail' => 'You have not yet added your payment method in the billing page and will have reduced rate limits of 3 RPM and 10K TPM.']);

    return;
}

// Two directions, databases and everything else, so that the test's original query finds the two database articles.
$dim  = $body['output_dimension'] ?? 1024;
$data = [];
foreach ((array) ($body['input'] ?? []) as $i => $text) {
    $v    = array_fill(0, $dim, 0.0);
    $v[preg_match('/mongodb|nosql|database/i', $text) ? 0 : 1] = 1.0;
    $data[] = ['object' => 'embedding', 'index' => $i, 'embedding' => base64_encode(pack('g*', ...$v))];
}

echo json_encode(['object' => 'list', 'data' => $data, 'model' => $body['model'] ?? '', 'usage' => ['total_tokens' => 1]]);
