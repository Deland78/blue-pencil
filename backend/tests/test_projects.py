def test_create_project(test_client):
    project_data = {
        "title": "Test Project",
        "genre": ["Sci-Fi"],
        "target_audience": "Adult",
        "description": "A test project description"
    }
    response = test_client.post("/projects/", json=project_data)
    print(f"Create response: {response.json()}")
    assert response.status_code == 200
    data = response.json()
    assert data["title"] == "Test Project"
    assert data["owner_id"] is not None

def test_list_projects(test_client):
    # Create a project first
    project_data = {
        "title": "My Project",
        "genre": ["Fantasy"],
        "target_audience": "YA",
        "description": "Desc"
    }
    test_client.post("/projects/", json=project_data)

    response = test_client.get("/projects/")
    assert response.status_code == 200
    data = response.json()
    assert len(data) >= 1
    assert data[0]["title"] == "My Project"

def test_get_project(test_client):
    project_data = {
        "title": "Single Project",
        "genre": ["Horror"],
        "target_audience": "Adult",
        "description": "Desc"
    }
    create_res = test_client.post("/projects/", json=project_data)
    data = create_res.json()
    project_id = data.get("id") or data.get("_id")

    response = test_client.get(f"/projects/{project_id}")
    assert response.status_code == 200
    assert response.json()["title"] == "Single Project"

def test_delete_project(test_client):
    project_data = {
        "title": "To Delete",
        "genre": ["Drama"],
        "target_audience": "Adult",
        "description": "Desc"
    }
    create_res = test_client.post("/projects/", json=project_data)
    data = create_res.json()
    project_id = data.get("id") or data.get("_id")

    response = test_client.delete(f"/projects/{project_id}")
    assert response.status_code == 200

    # Verify it's gone
    get_res = test_client.get(f"/projects/{project_id}")
    assert get_res.status_code == 404
