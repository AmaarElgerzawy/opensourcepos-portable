<?php

declare(strict_types=1);

$required = ['OSPOS_DB_HOST', 'OSPOS_DB_PORT', 'OSPOS_DB_USER', 'OSPOS_DB_PASS', 'OSPOS_NEW_PASSWORD'];
$env = [];
foreach ($required as $name) {
    $value = getenv($name);
    if ($value === false || $value === '') {
        fwrite(STDERR, "missing $name\n");
        exit(2);
    }
    $env[$name] = $value;
}

mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);

try {
    $db = new mysqli($env['OSPOS_DB_HOST'], $env['OSPOS_DB_USER'], $env['OSPOS_DB_PASS'], 'ospos', (int) $env['OSPOS_DB_PORT']);
    $hash = password_hash($env['OSPOS_NEW_PASSWORD'], PASSWORD_DEFAULT);
    $statement = $db->prepare("UPDATE ospos_employees SET password = ?, hash_version = 2 WHERE username = 'admin'");
    $statement->bind_param('s', $hash);
    $statement->execute();
    $matched = $db->info !== null && preg_match('/Rows matched: (\d+)/', $db->info, $m) === 1 ? (int) $m[1] : $statement->affected_rows;
} catch (mysqli_sql_exception $e) {
    fwrite(STDERR, $e->getMessage() . "\n");
    exit(3);
}

exit($matched === 1 ? 0 : 4);
