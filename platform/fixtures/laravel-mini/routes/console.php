<?php

use App\Jobs\SendPostDigest;
use Illuminate\Support\Facades\Schedule;

Schedule::job(new SendPostDigest)->dailyAt('07:00');
