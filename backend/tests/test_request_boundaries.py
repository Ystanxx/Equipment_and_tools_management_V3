import pytest


@pytest.mark.parametrize('route', ['borrow-orders', 'return-orders'])
@pytest.mark.parametrize('params', [
    {'page': 0}, {'page': -1}, {'page_size': 0}, {'page_size': -1},
    {'page_size': 101}, {'status': 'INVALID_STATUS'}, {'page': 'abc'},
])
def test_invalid_order_parameters_are_client_errors(client, auth_headers, route, params):
    response = client.get('/api/v1/' + route, params=params, headers=auth_headers)
    assert response.status_code == 422
    assert response.headers['content-type'].startswith('application/json')


@pytest.mark.parametrize('route', ['borrow-orders', 'return-orders'])
@pytest.mark.parametrize('size', [1, 100])
def test_valid_order_filters_and_page_boundaries(client, auth_headers, route, size):
    response = client.get('/api/v1/' + route, headers=auth_headers,
                          params={'page': 1, 'page_size': size, 'status': 'PENDING_APPROVAL'})
    assert response.status_code == 200
    assert response.json()['data']['items'] == []


@pytest.mark.parametrize('path', [
    '/robots.txt', '/.env', '/.git/config', '/unknown-page', '/unknown.js',
    '/..%2FREADME.md', '/%2e%2e%2fREADME.md', '/%252e%252e%252fREADME.md',
    '/%00', '/css/%00', '/uploads/%00',
    *[prefix + 'x' * 300 for prefix in ['/', '/css/', '/js/', '/uploads/', '/static/']],
])
def test_unknown_or_unsafe_paths_are_404(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert response.headers['content-type'].startswith('application/json')
    assert 'x-request-id' in response.headers


@pytest.mark.parametrize('path', ['/', '/index.html'])
def test_index_head_and_get_agree(client, path):
    get = client.get(path)
    head = client.head(path)
    assert head.status_code == get.status_code == 200
    assert head.content == b''
    for key in ['content-type', 'content-length', 'etag', 'cache-control']:
        assert head.headers[key] == get.headers[key]
    assert client.head(path, headers={'If-None-Match': head.headers['etag']}).status_code == 304
