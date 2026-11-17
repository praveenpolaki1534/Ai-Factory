<?php

namespace Database\Seeders;

use App\Models\Post;
use App\Models\User;
use Illuminate\Database\Seeder;

class DatabaseSeeder extends Seeder
{
    public function run(): void
    {
        $admin = User::create([
            'name' => 'Admin',
            'email' => 'admin@example.test',
            'password' => 'aifp_test_password',
            'is_admin' => true,
        ]);

        Post::create([
            'user_id' => $admin->id,
            'title' => 'Hello',
            'slug' => 'hello',
            'body' => 'The first post.',
            'published_at' => now(),
        ]);
    }
}
