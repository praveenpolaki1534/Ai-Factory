<?php

namespace Tests\Feature;

use App\Models\Post;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class PostTest extends TestCase
{
    use RefreshDatabase;

    public function test_published_posts_are_listed(): void
    {
        Post::factory()->create(['published_at' => now()]);
        $this->getJson('/api/posts')->assertOk()->assertJsonCount(1, 'data');
    }

    public function test_a_post_is_shown_with_its_author(): void
    {
        $post = Post::factory()->create();
        $this->getJson("/api/posts/{$post->id}")->assertOk()->assertJsonPath('author.id', $post->user_id);
    }

    public function test_a_guest_cannot_create_a_post(): void
    {
        $this->postJson('/api/posts', ['title' => 'x', 'body' => 'y'])->assertUnauthorized();
    }

    public function test_a_user_creates_a_post_with_a_slug(): void
    {
        $user = User::factory()->create();
        $this->actingAs($user)->postJson('/api/posts', ['title' => 'Hello World', 'body' => 'Text'])
            ->assertCreated()->assertJsonPath('slug', 'hello-world');
    }

    public function test_the_title_is_required(): void
    {
        $user = User::factory()->create();
        $this->actingAs($user)->postJson('/api/posts', ['body' => 'Text'])
            ->assertUnprocessable()->assertJsonValidationErrors('title');
    }

    public function test_only_the_author_updates_a_post(): void
    {
        $post = Post::factory()->create();
        $other = User::factory()->create();
        $this->actingAs($other)->putJson("/api/posts/{$post->id}", ['title' => 'x', 'body' => 'y'])
            ->assertForbidden();
    }

    public function test_an_admin_deletes_any_post(): void
    {
        $post = Post::factory()->create();
        $admin = User::factory()->create(['is_admin' => true]);
        $this->actingAs($admin)->deleteJson("/api/posts/{$post->id}")->assertNoContent();
        $this->assertSoftDeleted($post);
    }
}
