<?php

namespace App\Http\Controllers;

use App\Models\Post;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

class CommentController extends Controller
{
    public function store(Request $request, Post $post): JsonResponse
    {
        $data = $request->validate([
            'body' => 'required|string|max:2000',
        ]);

        $comment = $post->comments()->create([
            'body' => $data['body'],
            'user_id' => $request->user()->id,
        ]);

        return response()->json($comment, 201);
    }
}
