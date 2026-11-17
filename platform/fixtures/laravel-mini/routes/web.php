<?php

use App\Http\Controllers\AuthController;
use Illuminate\Support\Facades\Route;

// Session login for the web pages.
Route::get('/login', [AuthController::class, 'showLogin'])->name('login');
Route::post('/login', [AuthController::class, 'login']);
Route::post('/logout', [AuthController::class, 'logout'])->middleware('auth')->name('logout');
