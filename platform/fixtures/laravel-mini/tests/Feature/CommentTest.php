<?php

namespace Tests\Feature;

use App\Models\Post;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class CommentTest extends TestCase
{
    use RefreshDatabase;

    public function test_a_user_comments_on_a_post(): void
    {
        $post = Post::factory()->create();
        $user = User::factory()->create();
        $this->actingAs($user)->postJson("/api/posts/{$post->id}/comments", ['body' => 'Nice'])
            ->assertCreated()->assertJsonPath('user_id', $user->id);
    }
}
