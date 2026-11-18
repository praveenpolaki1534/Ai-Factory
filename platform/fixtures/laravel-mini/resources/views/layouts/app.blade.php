<!DOCTYPE html>
<html lang="{{ str_replace('_', '-', app()->getLocale()) }}">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>@yield('title', 'Mini Blog')</title>
    <style>
        body { font-family: Georgia, serif; margin: 0; background: #faf8f3; color: #222; }
        header { background: #2c3e50; color: #fff; padding: 12px 24px; display: flex; gap: 24px; align-items: center; }
        header a { color: #ecf0f1; text-decoration: none; }
        main { max-width: 720px; margin: 32px auto; padding: 0 16px; }
        footer { text-align: center; color: #888; font-size: 13px; padding: 24px; }
    </style>
</head>
<body>
    <header>
        <strong>Mini Blog</strong>
        <nav>
            <a href="/">Home</a>
            <a href="/api/posts">Posts</a>
        </nav>
        @auth
            <form method="POST" action="{{ route('logout') }}">
                @csrf
                <button type="submit">Log out</button>
            </form>
        @else
            <a href="{{ route('login') }}">Log in</a>
        @endauth
    </header>
    <main>
        @yield('content')
    </main>
    <footer>Mini Blog &middot; a small Laravel application</footer>
</body>
</html>
