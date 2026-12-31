<?php
// Answers every HTTPS request on 127.0.0.1:443 with the 503 seen in the CI log. Arguments: certificate, key.
$context = stream_context_create(['ssl' => ['local_cert' => $argv[1], 'local_pk' => $argv[2]]]);
$server = stream_socket_server('tls://127.0.0.1:443', $errno, $error, STREAM_SERVER_BIND | STREAM_SERVER_LISTEN, $context);
$server || exit("server: $error\n");
while (true) {
    if (!$connection = @stream_socket_accept($server, 3600)) {
        continue;
    }
    while (($line = fgets($connection)) !== false && rtrim($line) !== '') {
    }
    fwrite($connection, "HTTP/1.1 503 Backend.max_conn reached\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
    fclose($connection);
}
