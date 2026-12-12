"""The example order portal (sections 5.4, 6.2 and 9.4) running on the framework."""

import re

import pytest

from conftest import EXAMPLE_APP
from rhcframe.testing import TestApp


@pytest.fixture
def portal():
    app = TestApp(EXAMPLE_APP / "app.yaml")
    yield app
    app.close()


def test_order_flow_with_form_and_json(portal):
    portal.login_as("buyer@example.com", name="Buyer")
    page = portal.get("/rhc/orders.new.page")
    assert page.status_code == 200 and 'data-view-url="/rhc/orders.view.page"' in page.text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    placed = portal.post("/rhc/orders.new.page", data={"csrf_token": token, "product_id": "p-100", "quantity": "2"})
    assert placed.url.path == "/rhc/orders.view.page" and "Order placed" in placed.text
    created = portal.post_rhc("orders.create", json={"product_id": "p-300", "quantity": 1})
    assert created.json()["status"] == "created"
    fetched = portal.get_rhc("orders.get", {"order_id": created.json()["order_id"]}).json()
    assert fetched["product_id"] == "p-300"
    assert portal.session().data["last_order_id"] == created.json()["order_id"]
    listing = portal.get("/rhc/orders.list.page").text
    assert listing.count("/rhc/orders.view.page?order_id=") == 2


def test_orders_are_private_to_their_owner(portal):
    portal.login_as("alice@example.com")
    order_id = portal.post_rhc("orders.create", json={"product_id": "p-100", "quantity": 1}).json()["order_id"]
    portal.login_as("bob@example.com")
    assert portal.get_rhc("orders.get", {"order_id": order_id}).status_code == 404
    assert portal.get("/rhc/orders.view.page", params={"order_id": order_id}).status_code == 404


def test_business_rule_in_before(portal):
    portal.login_as("buyer@example.com")
    response = portal.post_rhc("orders.create", json={"product_id": "nope", "quantity": 1})
    assert response.status_code == 422 and response.json()["error"]["details"][0]["field"] == "product_id"


def test_form_errors_rerender(portal):
    portal.login_as("buyer@example.com")
    response = portal.post("/rhc/orders.new.page", data={"csrf_token": portal.csrf_token, "product_id": "p-100",
                                                         "quantity": "0"})
    assert response.status_code == 422 and "quantity" in response.text


def test_static_assets_and_rhc_js(portal):
    assert portal.get("/static/orders_new.js").status_code == 200
    assert "rhc.call" in portal.get("/static/orders_new.js").text
