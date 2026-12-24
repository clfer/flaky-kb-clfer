<?php
// usleep() of the product (GuzzleHttpHandler, for responses without a pause handler) ending EARLY_MS early, as
// measured on Windows: a relative timer counts from the last system clock tick, up to 15.6 ms before the call.
namespace Symfony\Component\HttpClient;

function usleep(int $us): void
{
    \usleep((int) max(0, $us - 1000 * (float) (getenv('EARLY_MS') ?: 0)));
}
