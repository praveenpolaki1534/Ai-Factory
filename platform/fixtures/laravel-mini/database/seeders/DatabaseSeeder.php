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

        // A second user who owns nothing: the posts' policy refuses them the admin's post.
        User::create([
            'name' => 'Writer',
            'email' => 'writer@example.test',
            'password' => 'aifp_test_writer_password',
            'is_admin' => false,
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
