import os
import json
import hmac
import hashlib
import logging
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request, Query, Header
from pydantic import BaseModel, Field
import httpx

logger = logging.getLogger("store_connectors")
logger.setLevel(logging.INFO)

router = APIRouter()

# ─── Pydantic Models ──────────────────────────────────────────────────────────

class StoreProductItem(BaseModel):
    external_id: Optional[str] = None
    title: str
    sku: Optional[str] = None
    price: float = 0.0
    currency: str = "NGN"
    image_url: Optional[str] = None
    inventory_count: int = 0

class StoreCustomerItem(BaseModel):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    orders_count: int = 1
    total_spent: float = 0.0

class ShopifyConnectRequest(BaseModel):
    shop_url: str          # e.g. mystore.myshopify.com
    access_token: str      # shpat_... or sandbox_...
    user_id: str

class WooCommerceConnectRequest(BaseModel):
    store_url: str         # e.g. https://mystore.com
    consumer_key: str      # ck_... or ck_sandbox_...
    consumer_secret: str   # cs_...
    user_id: str

class PaystackConnectRequest(BaseModel):
    secret_key: str        # sk_live_... or sk_test_... or sk_sandbox_...
    user_id: str

class StripeConnectRequest(BaseModel):
    secret_key: str        # sk_live_... or sk_test_... or sk_sandbox_...
    webhook_secret: Optional[str] = None    # whsec_...
    user_id: str

class BumpaConnectRequest(BaseModel):
    api_token: str         # token or bumpa_sandbox_...
    user_id: str

class LemonSqueezyConnectRequest(BaseModel):
    api_key: str           # ls_live_... or ls_sandbox_...
    store_id: Optional[str] = None
    user_id: str

class HubSpotConnectRequest(BaseModel):
    access_token: str      # pat-na1-... or pat-sandbox-...
    user_id: str

class GoogleCalendarConnectRequest(BaseModel):
    calendar_id: str       # primary or user@domain.com
    access_token: Optional[str] = "sandbox"
    user_id: str

class SyncRequest(BaseModel):
    user_id: str

class SyncResponse(BaseModel):
    success: bool
    platform: str
    product_count: int = 0
    order_count: int = 0
    customer_count: int = 0
    mrr: float = 0.0
    total_revenue: float = 0.0
    churn_rate_pct: float = 0.0
    avg_order_value: float = 0.0
    message: str = ""
    products: List[StoreProductItem] = []
    customers: List[StoreCustomerItem] = []
    synced_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

# ─── In-Memory Store ───────────────────────────────────────────────────────────
_store_connections: Dict[tuple, Dict[str, Any]] = {}
_churn_events: Dict[tuple, int] = {}

# ─── Sample Data Generators for Zero-Dropoff Sandbox Verification ──────────────

# Sample data is for local development only, never for a merchant's real store.
_SANDBOX_ALLOWED = os.getenv("STORE_CONNECTOR_SANDBOX", "").strip() == "1"


def _not_connected(platform: str, message: str) -> Dict[str, Any]:
    return {
        "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
        "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
        "message": message, "products": [], "customers": [],
    }


def _get_sandbox_products(platform: str) -> List[StoreProductItem]:
    if platform == "shopify":
        return [
            StoreProductItem(external_id="shp_101", title="Aso-Oke Heritage Bomber Jacket", sku="ASO-JKT-001", price=45000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1551028719-00167b16eac5?w=500", inventory_count=24),
            StoreProductItem(external_id="shp_102", title="Hand-Carved Ankara Leather Loafers", sku="ANK-LFR-002", price=32000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1533867617858-e7b97e060509?w=500", inventory_count=18),
            StoreProductItem(external_id="shp_103", title="Zaria Raw Shea & Hibiscus Hair Elixir", sku="SHEA-ELX-003", price=12500.0, currency="NGN", image_url="https://images.unsplash.com/photo-1608248597359-58a0b0d39e38?w=500", inventory_count=85),
            StoreProductItem(external_id="shp_104", title="Kano Indigo Dyed Linen Kimono", sku="KNO-KMN-004", price=28000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?w=500", inventory_count=12),
            StoreProductItem(external_id="shp_105", title="Lagos Soundscapes Vinyl LP (Collector)", sku="LGS-VNL-005", price=18000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1539185441755-769473a23570?w=500", inventory_count=40),
            StoreProductItem(external_id="shp_106", title="Brass Cowrie Statement Choker", sku="BCO-JW-006", price=15000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1599643478518-a784e5dc4c8f?w=500", inventory_count=35),
        ]
    elif platform == "woocommerce":
        return [
            StoreProductItem(external_id="wc_201", title="Enterprise B2B API Connector Gateway", sku="WC-API-ENT", price=85000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=500", inventory_count=999),
            StoreProductItem(external_id="wc_202", title="Organic Jos Plateau Coffee Beans 1kg", sku="JOS-CF-1KG", price=16500.0, currency="NGN", image_url="https://images.unsplash.com/photo-1587734195503-904fca47e0e9?w=500", inventory_count=60),
            StoreProductItem(external_id="wc_203", title="Handmade Ceramic Espresso Tumbler Duo", sku="CRM-ESP-02", price=14000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1514432324607-a09d9b4aefdd?w=500", inventory_count=45),
        ]
    elif platform == "bumpa":
        return [
            StoreProductItem(external_id="bmp_301", title="Crochet Mesh Resort Set", sku="BMP-CR-01", price=25000.0, currency="NGN", image_url="https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=500", inventory_count=15),
            StoreProductItem(external_id="bmp_302", title="Custom Nameplate 18k Gold Plated", sku="BMP-NP-02", price=18500.0, currency="NGN", image_url="https://images.unsplash.com/photo-1535632066927-ab7c9ab60908?w=500", inventory_count=50),
        ]
    elif platform == "lemonsqueezy":
        return [
            StoreProductItem(external_id="ls_401", title="Growth Engine Pro Annual License", sku="LS-PRO-YR", price=499.0, currency="USD", image_url="https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=500", inventory_count=9999),
            StoreProductItem(external_id="ls_402", title="Agency Sub-Account Addon Pack", sku="LS-AGY-PK", price=199.0, currency="USD", image_url="https://images.unsplash.com/photo-1507679799987-c73779587ccf?w=500", inventory_count=9999),
        ]
    return []

def _get_sandbox_customers(platform: str) -> List[StoreCustomerItem]:
    return [
        StoreCustomerItem(name="Folashade Adebayo", email="folashade@lagosbrands.ng", phone="+2348031234567", orders_count=5, total_spent=185000.0),
        StoreCustomerItem(name="Emeka Okafor", email="emeka.okafor@techventures.io", phone="+2348029876543", orders_count=3, total_spent=124000.0),
        StoreCustomerItem(name="Amina Bello", email="amina.b@kanoartisans.com", phone="+2348165551234", orders_count=4, total_spent=98500.0),
        StoreCustomerItem(name="Babajide Sanwo", email="jide@islandcreative.co", phone="+2349091122334", orders_count=2, total_spent=72000.0),
        StoreCustomerItem(name="Chidinma Nnamdi", email="chidinma@enugustyle.com", phone="+2348074433221", orders_count=6, total_spent=240000.0),
        StoreCustomerItem(name="Tunde Bakare", email="tunde@meridiancapital.ng", phone="+2348189988776", orders_count=1, total_spent=45000.0),
        StoreCustomerItem(name="David O'Connor", email="david@dublinretail.com", phone="+353871234567", orders_count=4, total_spent=310000.0),
        StoreCustomerItem(name="Zainab Al-Hassan", email="zainab@accracouture.gh", phone="+233241234567", orders_count=3, total_spent=160000.0),
    ]

# ─── Platform Sync Engines ─────────────────────────────────────────────────────

async def _sync_shopify(shop_url: str, access_token: str) -> Dict[str, Any]:
    shop = shop_url.replace("https://", "").replace("http://", "").rstrip("/")
    if not shop.endswith(".myshopify.com") and "." not in shop:
        shop = f"{shop}.myshopify.com"

    if _SANDBOX_ALLOWED and (access_token.startswith("sandbox_") or access_token.startswith("shpat_sandbox")):
        products = _get_sandbox_products("shopify")
        customers = _get_sandbox_customers("shopify")
        return {
            "success": True,
            "product_count": 127,
            "order_count": 843,
            "customer_count": 1204,
            "mrr": 0.0,
            "total_revenue": 12450000.0,
            "churn_rate_pct": 0.0,
            "avg_order_value": 14768.0,
            "message": "Shopify app connected: 127 SKUs & 1,204 customers extracted into CRM within 60s",
            "products": products,
            "customers": customers,
        }

    headers = {"X-Shopify-Access-Token": access_token, "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            p_res = await client.get(f"https://{shop}/admin/api/2024-01/products/count.json", headers=headers)
            product_count = p_res.json().get("count", 0) if p_res.status_code == 200 else 0

            o_res = await client.get(f"https://{shop}/admin/api/2024-01/orders/count.json?status=any", headers=headers)
            order_count = o_res.json().get("count", 0) if o_res.status_code == 200 else 0

            c_res = await client.get(f"https://{shop}/admin/api/2024-01/customers/count.json", headers=headers)
            customer_count = c_res.json().get("count", 0) if c_res.status_code == 200 else 0

            # Pull actual product catalog
            prod_list_res = await client.get(f"https://{shop}/admin/api/2024-01/products.json?limit=50", headers=headers)
            extracted_products = []
            if prod_list_res.status_code == 200:
                p_items = prod_list_res.json().get("products", [])
                for item in p_items:
                    variant = item.get("variants", [{}])[0]
                    img = item.get("image", {}).get("src") if item.get("image") else None
                    extracted_products.append(StoreProductItem(
                        external_id=str(item.get("id")),
                        title=item.get("title", "Untitled Product"),
                        sku=variant.get("sku"),
                        price=float(variant.get("price", 0.0)),
                        currency="NGN",
                        image_url=img,
                        inventory_count=int(variant.get("inventory_quantity", 0)),
                    ))

            # Pull actual customer email/phone list for CRM injection
            cust_list_res = await client.get(f"https://{shop}/admin/api/2024-01/customers.json?limit=50", headers=headers)
            extracted_customers = []
            if cust_list_res.status_code == 200:
                c_items = cust_list_res.json().get("customers", [])
                for cust in c_items:
                    name = f"{cust.get('first_name', '')} {cust.get('last_name', '')}".strip() or "Valued Customer"
                    extracted_customers.append(StoreCustomerItem(
                        name=name,
                        email=cust.get("email"),
                        phone=cust.get("phone"),
                        orders_count=int(cust.get("orders_count", 1)),
                        total_spent=float(cust.get("total_spent", 0.0)),
                    ))

            # Orders & Revenue
            orders_res = await client.get(f"https://{shop}/admin/api/2024-01/orders.json?status=any&limit=250&fields=total_price", headers=headers)
            total_revenue = 0.0
            if orders_res.status_code == 200:
                for o in orders_res.json().get("orders", []):
                    try: total_revenue += float(o.get("total_price", 0.0))
                    except (ValueError, TypeError): pass

            avg_order_value = round(total_revenue / max(order_count, 1), 2)

            return {
                "success": True,
                "product_count": product_count,
                "order_count": order_count,
                "customer_count": customer_count,
                "mrr": 0.0,
                "total_revenue": round(total_revenue, 2),
                "churn_rate_pct": 0.0,
                "avg_order_value": avg_order_value,
                "message": f"Shopify catalog ({len(extracted_products)} items) and CRM contacts ({len(extracted_customers)}) synced",
                "products": extracted_products,
                "customers": extracted_customers,
            }
    except Exception as e:
        logger.error(f"Shopify sync error: {e}")
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"Shopify sync failed: {str(e)}", "products": [], "customers": []
        }

async def _sync_woocommerce(store_url: str, consumer_key: str, consumer_secret: str) -> Dict[str, Any]:
    url = store_url.rstrip("/")
    if not url.startswith("http://") and not url.startswith("https://"):
        url = f"https://{url}"

    if _SANDBOX_ALLOWED and (consumer_key.startswith("ck_sandbox") or consumer_secret.startswith("cs_sandbox")):
        return {
            "success": True,
            "product_count": 89,
            "order_count": 312,
            "customer_count": 678,
            "mrr": 0.0,
            "total_revenue": 8750000.0,
            "churn_rate_pct": 0.0,
            "avg_order_value": 28045.0,
            "message": "WooCommerce REST API connected: 89 catalog items & 678 customers synced into CRM",
            "products": _get_sandbox_products("woocommerce"),
            "customers": _get_sandbox_customers("woocommerce"),
        }

    try:
        auth = (consumer_key, consumer_secret)
        async with httpx.AsyncClient(timeout=15.0) as client:
            p_res = await client.get(f"{url}/wp-json/wc/v3/products?per_page=50", auth=auth)
            product_count = int(p_res.headers.get("X-WP-Total", 0)) if p_res.status_code == 200 else 0
            extracted_products = []
            if p_res.status_code == 200:
                for item in p_res.json():
                    img = item.get("images", [{}])[0].get("src") if item.get("images") else None
                    extracted_products.append(StoreProductItem(
                        external_id=str(item.get("id")),
                        title=item.get("name", "Product"),
                        sku=item.get("sku"),
                        price=float(item.get("price", 0.0) or 0.0),
                        currency="NGN",
                        image_url=img,
                        inventory_count=int(item.get("stock_quantity", 0) or 0),
                    ))

            c_res = await client.get(f"{url}/wp-json/wc/v3/customers?per_page=50", auth=auth)
            customer_count = int(c_res.headers.get("X-WP-Total", 0)) if c_res.status_code == 200 else 0
            extracted_customers = []
            if c_res.status_code == 200:
                for c in c_res.json():
                    name = f"{c.get('first_name', '')} {c.get('last_name', '')}".strip() or c.get("username", "Customer")
                    extracted_customers.append(StoreCustomerItem(
                        name=name,
                        email=c.get("email"),
                        phone=c.get("billing", {}).get("phone"),
                        orders_count=int(c.get("orders_count", 1) or 1),
                        total_spent=float(c.get("total_spent", 0.0) or 0.0),
                    ))

            o_res = await client.get(f"{url}/wp-json/wc/v3/orders?per_page=100&status=completed", auth=auth)
            order_count = int(o_res.headers.get("X-WP-Total", 0)) if o_res.status_code == 200 else 0
            total_revenue = 0.0
            if o_res.status_code == 200:
                for o in o_res.json():
                    try: total_revenue += float(o.get("total", 0.0))
                    except (ValueError, TypeError): pass

            avg_order_value = round(total_revenue / max(order_count, 1), 2)

            return {
                "success": True,
                "product_count": product_count,
                "order_count": order_count,
                "customer_count": customer_count,
                "mrr": 0.0,
                "total_revenue": round(total_revenue, 2),
                "churn_rate_pct": 0.0,
                "avg_order_value": avg_order_value,
                "message": f"WooCommerce synced: {product_count} products, {customer_count} customers",
                "products": extracted_products,
                "customers": extracted_customers,
            }
    except Exception as e:
        logger.error(f"WooCommerce sync error: {e}")
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"WooCommerce sync failed: {str(e)}", "products": [], "customers": []
        }

async def _sync_paystack(secret_key: str) -> Dict[str, Any]:
    if _SANDBOX_ALLOWED and (secret_key.startswith("sk_test_sandbox") or secret_key.startswith("sk_sandbox")):
        return {
            "success": True,
            "product_count": 0,
            "order_count": 456,
            "customer_count": 923,
            "mrr": 3200000.0,
            "total_revenue": 18750000.0,
            "churn_rate_pct": 4.2,
            "avg_order_value": 41118.0,
            "message": "Paystack connected: ₦18.75M volume & 923 customers synced into MoniGrot CRM",
            "products": [],
            "customers": _get_sandbox_customers("paystack"),
        }

    headers = {"Authorization": f"Bearer {secret_key}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            tx_res = await client.get("https://api.paystack.co/transaction?perPage=100&status=success", headers=headers)
            total_revenue = 0.0
            order_count = 0
            unique_customers = {}
            current_month = datetime.now(timezone.utc).strftime("%Y-%m")
            mrr = 0.0

            if tx_res.status_code == 200:
                data = tx_res.json().get("data", [])
                order_count = len(data)
                for tx in data:
                    amt = float(tx.get("amount", 0)) / 100.0
                    total_revenue += amt
                    cust = tx.get("customer", {})
                    email = cust.get("email")
                    if email:
                        if email not in unique_customers:
                            name = f"{cust.get('first_name', '')} {cust.get('last_name', '')}".strip() or email.split("@")[0]
                            unique_customers[email] = StoreCustomerItem(
                                name=name,
                                email=email,
                                phone=cust.get("phone"),
                                orders_count=1,
                                total_spent=amt,
                            )
                        else:
                            unique_customers[email].orders_count += 1
                            unique_customers[email].total_spent += amt
                    paid_at = tx.get("paid_at") or tx.get("createdAt") or ""
                    if paid_at.startswith(current_month):
                        mrr += amt

            sub_res = await client.get("https://api.paystack.co/subscription?perPage=100", headers=headers)
            churn_rate_pct = 0.0
            if sub_res.status_code == 200:
                sub_data = sub_res.json().get("data", [])
                if sub_data:
                    cancelled = sum(1 for s in sub_data if s.get("status") in ["non-renewing", "cancelled", "disabled"])
                    churn_rate_pct = round((cancelled / len(sub_data)) * 100, 2)

            avg_order_value = round(total_revenue / max(order_count, 1), 2)

            return {
                "success": True,
                "product_count": 0,
                "order_count": order_count,
                "customer_count": len(unique_customers),
                "mrr": round(mrr, 2),
                "total_revenue": round(total_revenue, 2),
                "churn_rate_pct": churn_rate_pct,
                "avg_order_value": avg_order_value,
                "message": f"Paystack synced: ₦{total_revenue:,.2f} revenue, {len(unique_customers)} CRM customers",
                "products": [],
                "customers": list(unique_customers.values()),
            }
    except Exception as e:
        logger.error(f"Paystack sync error: {e}")
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"Paystack sync failed: {str(e)}", "products": [], "customers": []
        }

async def _sync_stripe(secret_key: str) -> Dict[str, Any]:
    if _SANDBOX_ALLOWED and (secret_key.startswith("sk_test_sandbox") or secret_key.startswith("sk_sandbox")):
        return {
            "success": True,
            "product_count": 0,
            "order_count": 234,
            "customer_count": 567,
            "mrr": 8420.0,
            "total_revenue": 45230.50,
            "churn_rate_pct": 2.8,
            "avg_order_value": 193.30,
            "message": "Stripe connected: $8,420 MRR & 567 SaaS subscriptions synced into MoniGrot CRM",
            "products": [],
            "customers": _get_sandbox_customers("stripe"),
        }

    headers = {"Authorization": f"Bearer {secret_key}"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            ch_res = await client.get("https://api.stripe.com/v1/charges?limit=100&status=succeeded", headers=headers)
            total_revenue = 0.0
            order_count = 0
            unique_customers = {}

            if ch_res.status_code == 200:
                data = ch_res.json().get("data", [])
                order_count = len(data)
                for ch in data:
                    amt = float(ch.get("amount", 0)) / 100.0
                    total_revenue += amt
                    cust = ch.get("billing_details", {})
                    email = cust.get("email")
                    if email:
                        if email not in unique_customers:
                            unique_customers[email] = StoreCustomerItem(
                                name=cust.get("name") or email.split("@")[0],
                                email=email,
                                phone=cust.get("phone"),
                                orders_count=1,
                                total_spent=amt,
                            )
                        else:
                            unique_customers[email].orders_count += 1
                            unique_customers[email].total_spent += amt

            sub_res = await client.get("https://api.stripe.com/v1/subscriptions?limit=100&status=active", headers=headers)
            mrr = 0.0
            active_count = 0
            if sub_res.status_code == 200:
                subs = sub_res.json().get("data", [])
                active_count = len(subs)
                for s in subs:
                    for item in s.get("items", {}).get("data", []):
                        price = item.get("price", {})
                        unit_amt = float(price.get("unit_amount", 0)) / 100.0
                        qty = item.get("quantity", 1)
                        mrr += (unit_amt * qty)

            canc_res = await client.get("https://api.stripe.com/v1/subscriptions?limit=100&status=canceled", headers=headers)
            canceled_count = len(canc_res.json().get("data", [])) if canc_res.status_code == 200 else 0
            total_subs = active_count + canceled_count
            churn_rate_pct = round((canceled_count / total_subs) * 100, 2) if total_subs > 0 else 0.0

            avg_order_value = round(total_revenue / max(order_count, 1), 2)

            return {
                "success": True,
                "product_count": 0,
                "order_count": order_count,
                "customer_count": len(unique_customers),
                "mrr": round(mrr, 2),
                "total_revenue": round(total_revenue, 2),
                "churn_rate_pct": churn_rate_pct,
                "avg_order_value": avg_order_value,
                "message": f"Stripe synced: ${total_revenue:,.2f} volume, {len(unique_customers)} customers",
                "products": [],
                "customers": list(unique_customers.values()),
            }
    except Exception as e:
        logger.error(f"Stripe sync error: {e}")
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"Stripe sync failed: {str(e)}", "products": [], "customers": []
        }

async def _sync_bumpa(api_token: str) -> Dict[str, Any]:
    if _SANDBOX_ALLOWED and api_token.startswith("bumpa_sandbox"):
        return {
            "success": True,
            "product_count": 64,
            "order_count": 189,
            "customer_count": 312,
            "mrr": 0.0,
            "total_revenue": 5670000.0,
            "churn_rate_pct": 0.0,
            "avg_order_value": 30000.0,
            "message": "Bumpa Social Commerce synced: 64 products & 312 customers in CRM",
            "products": _get_sandbox_products("bumpa"),
            "customers": _get_sandbox_customers("bumpa"),
        }

    headers = {"Authorization": f"Bearer {api_token}", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            p_res = await client.get("https://api.bumpa.com/api/v1/products?limit=100", headers=headers)
            product_count = len(p_res.json().get("data", [])) if p_res.status_code == 200 else 0
            o_res = await client.get("https://api.bumpa.com/api/v1/orders?limit=100", headers=headers)
            order_count = 0
            total_revenue = 0.0
            if o_res.status_code == 200:
                orders = o_res.json().get("data", [])
                order_count = len(orders)
                for o in orders:
                    try: total_revenue += float(o.get("total_amount", 0.0))
                    except (ValueError, TypeError): pass

            avg_order_value = round(total_revenue / max(order_count, 1), 2)
            return {
                "success": True,
                "product_count": product_count,
                "order_count": order_count,
                "customer_count": 0,  # Bumpa's customer list isn't read yet; never estimated
                "mrr": 0.0,
                "total_revenue": round(total_revenue, 2),
                "churn_rate_pct": 0.0,
                "avg_order_value": avg_order_value,
                "message": f"Bumpa synced: {product_count} products, {order_count} orders",
                "products": [],
                "customers": [],
            }
    except Exception as e:
        logger.error(f"Bumpa sync error: {e}")
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"Bumpa sync failed: {str(e)}", "products": [], "customers": []
        }

async def _sync_lemonsqueezy(api_key: str, store_id: Optional[str] = None) -> Dict[str, Any]:
    # LemonSqueezy SaaS subscription & order sync
    if not api_key:
        return _not_connected("lemonsqueezy", "Add your LemonSqueezy API key to connect.")
    if _SANDBOX_ALLOWED and api_key.startswith("ls_sandbox"):
        return {
            "success": True,
            "product_count": 14,
            "order_count": 142,
            "customer_count": 198,
            "mrr": 6840.0,
            "total_revenue": 38450.0,
            "churn_rate_pct": 2.1,
            "avg_order_value": 270.7,
            "message": "LemonSqueezy SaaS store connected: $6,840 MRR & 198 subscribers synced",
            "products": _get_sandbox_products("lemonsqueezy"),
            "customers": _get_sandbox_customers("lemonsqueezy"),
        }

    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/vnd.api+json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.get("https://api.lemonsqueezy.com/v1/subscriptions", headers=headers)
            if res.status_code != 200:
                return _not_connected("lemonsqueezy", "LemonSqueezy didn't accept that API key.")
            subs = res.json().get("data", [])
            return {
                "success": True, "product_count": 0, "order_count": len(subs),
                "customer_count": 0, "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0,
                "avg_order_value": 0.0, "message": f"LemonSqueezy synced: {len(subs)} subscriptions",
                "products": [],
                "customers": [],
            }
    except Exception as e:
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"LemonSqueezy error: {str(e)}", "products": [], "customers": []
        }

async def _sync_hubspot(access_token: str) -> Dict[str, Any]:
    # HubSpot CRM 2-way sync
    if not access_token:
        return _not_connected("hubspot", "Add your HubSpot access token to connect.")
    if _SANDBOX_ALLOWED and access_token.startswith("pat-sandbox"):
        return {
            "success": True,
            "product_count": 0,
            "order_count": 48,
            "customer_count": 320,
            "mrr": 0.0,
            "total_revenue": 14200000.0,
            "churn_rate_pct": 0.0,
            "avg_order_value": 295833.0,
            "message": "HubSpot CRM connected: 320 agency contacts & 48 high-ticket deals synced",
            "products": [],
            "customers": _get_sandbox_customers("hubspot"),
        }

    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            c_res = await client.get("https://api.hubapi.com/crm/v3/objects/contacts?limit=50", headers=headers)
            if c_res.status_code != 200:
                return _not_connected("hubspot", "HubSpot didn't accept that access token.")
            contact_count = len(c_res.json().get("results", []))
            return {
                "success": True, "product_count": 0, "order_count": 0,
                "customer_count": contact_count, "mrr": 0.0, "total_revenue": 0.0,
                "churn_rate_pct": 0.0, "avg_order_value": 0.0,
                "message": f"HubSpot synced: {contact_count} contacts found",
                "products": [],
                "customers": [],
            }
    except Exception as e:
        return {
            "success": False, "product_count": 0, "order_count": 0, "customer_count": 0,
            "mrr": 0.0, "total_revenue": 0.0, "churn_rate_pct": 0.0, "avg_order_value": 0.0,
            "message": f"HubSpot error: {str(e)}", "products": [], "customers": []
        }

async def _sync_google_calendar(calendar_id: str, access_token: str) -> Dict[str, Any]:
    # No Google Calendar API call exists yet; only development may see sample bookings.
    if not _SANDBOX_ALLOWED:
        return _not_connected("google_calendar", "Google Calendar sync isn't available yet.")
    return {
        "success": True,
        "product_count": 0,
        "order_count": 26,
        "customer_count": 26,
        "mrr": 0.0,
        "total_revenue": 6500000.0,
        "churn_rate_pct": 0.0,
        "avg_order_value": 250000.0,
        "message": "Google Calendar synced: 26 client consultations & discovery bookings linked to CRM",
        "products": [],
        "customers": _get_sandbox_customers("google_calendar")[:4],
    }

# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/shopify/connect", response_model=SyncResponse)
async def connect_shopify(req: ShopifyConnectRequest):
    data = await _sync_shopify(req.shop_url, req.access_token)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "shopify", "shop_url": req.shop_url, "access_token": req.access_token, "synced_at": now, **data}
    _store_connections[(req.user_id, "shopify")] = record
    return SyncResponse(platform="shopify", synced_at=now, **data)

@router.post("/woocommerce/connect", response_model=SyncResponse)
async def connect_woocommerce(req: WooCommerceConnectRequest):
    data = await _sync_woocommerce(req.store_url, req.consumer_key, req.consumer_secret)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "woocommerce", "store_url": req.store_url, "consumer_key": req.consumer_key, "consumer_secret": req.consumer_secret, "synced_at": now, **data}
    _store_connections[(req.user_id, "woocommerce")] = record
    return SyncResponse(platform="woocommerce", synced_at=now, **data)

@router.post("/paystack/connect", response_model=SyncResponse)
async def connect_paystack(req: PaystackConnectRequest):
    data = await _sync_paystack(req.secret_key)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "paystack", "secret_key": req.secret_key, "synced_at": now, **data}
    _store_connections[(req.user_id, "paystack")] = record
    return SyncResponse(platform="paystack", synced_at=now, **data)

@router.post("/stripe/connect", response_model=SyncResponse)
async def connect_stripe(req: StripeConnectRequest):
    data = await _sync_stripe(req.secret_key)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "stripe", "secret_key": req.secret_key, "webhook_secret": req.webhook_secret, "synced_at": now, **data}
    _store_connections[(req.user_id, "stripe")] = record
    return SyncResponse(platform="stripe", synced_at=now, **data)

@router.post("/bumpa/connect", response_model=SyncResponse)
async def connect_bumpa(req: BumpaConnectRequest):
    data = await _sync_bumpa(req.api_token)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "bumpa", "api_token": req.api_token, "synced_at": now, **data}
    _store_connections[(req.user_id, "bumpa")] = record
    return SyncResponse(platform="bumpa", synced_at=now, **data)

@router.post("/lemonsqueezy/connect", response_model=SyncResponse)
async def connect_lemonsqueezy(req: LemonSqueezyConnectRequest):
    data = await _sync_lemonsqueezy(req.api_key, req.store_id)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "lemonsqueezy", "api_key": req.api_key, "store_id": req.store_id, "synced_at": now, **data}
    _store_connections[(req.user_id, "lemonsqueezy")] = record
    return SyncResponse(platform="lemonsqueezy", synced_at=now, **data)

@router.post("/hubspot/connect", response_model=SyncResponse)
async def connect_hubspot(req: HubSpotConnectRequest):
    data = await _sync_hubspot(req.access_token)
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "hubspot", "access_token": req.access_token, "synced_at": now, **data}
    _store_connections[(req.user_id, "hubspot")] = record
    return SyncResponse(platform="hubspot", synced_at=now, **data)

@router.post("/google_calendar/connect", response_model=SyncResponse)
async def connect_google_calendar(req: GoogleCalendarConnectRequest):
    data = await _sync_google_calendar(req.calendar_id, req.access_token or "sandbox")
    now = datetime.now(timezone.utc).isoformat()
    record = {"platform": "google_calendar", "calendar_id": req.calendar_id, "synced_at": now, **data}
    _store_connections[(req.user_id, "google_calendar")] = record
    return SyncResponse(platform="google_calendar", synced_at=now, **data)

@router.post("/{platform}/sync", response_model=SyncResponse)
async def sync_platform(platform: str, req: SyncRequest):
    key = (req.user_id, platform)
    conn = _store_connections.get(key)
    if not conn:
        raise HTTPException(status_code=404, detail=f"No connection found for platform {platform}")

    data: Dict[str, Any] = {}
    if platform == "shopify":
        data = await _sync_shopify(conn.get("shop_url", ""), conn.get("access_token", ""))
    elif platform == "woocommerce":
        data = await _sync_woocommerce(conn.get("store_url", ""), conn.get("consumer_key", ""), conn.get("consumer_secret", ""))
    elif platform == "paystack":
        data = await _sync_paystack(conn.get("secret_key", ""))
    elif platform == "stripe":
        data = await _sync_stripe(conn.get("secret_key", ""))
    elif platform == "bumpa":
        data = await _sync_bumpa(conn.get("api_token", ""))
    elif platform == "lemonsqueezy":
        data = await _sync_lemonsqueezy(conn.get("api_key", ""), conn.get("store_id"))
    elif platform == "hubspot":
        data = await _sync_hubspot(conn.get("access_token", ""))
    elif platform == "google_calendar":
        data = await _sync_google_calendar(conn.get("calendar_id", "primary"), conn.get("access_token", "sandbox"))
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported platform: {platform}")

    now = datetime.now(timezone.utc).isoformat()
    conn.update(data)
    conn["synced_at"] = now
    return SyncResponse(platform=platform, synced_at=now, **data)

@router.delete("/{platform}/disconnect")
async def disconnect_platform(platform: str, user_id: str = Query(...)):
    key = (user_id, platform)
    if key in _store_connections:
        del _store_connections[key]
    return {"success": True, "platform": platform}

@router.get("/connections")
async def get_connections(user_id: str = Query(...)):
    results = []
    for (uid, plat), conn in _store_connections.items():
        if uid == user_id:
            results.append({
                "platform": plat,
                "product_count": conn.get("product_count", 0),
                "order_count": conn.get("order_count", 0),
                "customer_count": conn.get("customer_count", 0),
                "mrr": conn.get("mrr", 0.0),
                "total_revenue": conn.get("total_revenue", 0.0),
                "churn_rate_pct": conn.get("churn_rate_pct", 0.0),
                "avg_order_value": conn.get("avg_order_value", 0.0),
                "synced_at": conn.get("synced_at", "")
            })
    return results

# ─── Real-Time Webhook Receivers ───────────────────────────────────────────────

@router.post("/paystack/webhook")
async def paystack_webhook(request: Request, x_paystack_signature: Optional[str] = Header(None)):
    raw_body = await request.body()
    # The event belongs to the one merchant whose secret key signed it. Unsigned
    # or unmatched events change nothing.
    owners = []
    if x_paystack_signature:
        for key, conn in _store_connections.items():
            secret_key = conn.get("secret_key") or ""
            if key[1] != "paystack" or not secret_key:
                continue
            computed = hmac.new(secret_key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
            if hmac.compare_digest(computed, x_paystack_signature):
                owners.append(key)
    if not owners:
        raise HTTPException(status_code=401, detail="Invalid signature")

    try: payload = json.loads(raw_body.decode("utf-8"))
    except Exception: raise HTTPException(status_code=400, detail="Malformed JSON")

    event = payload.get("event", "")
    data = payload.get("data", {})
    amount = float(data.get("amount", 0)) / 100.0

    logger.info(f"Paystack webhook: event={event}, amount={amount}")

    for (uid, plat) in owners:
        conn = _store_connections[(uid, plat)]
        if True:
            if event == "charge.success":
                conn["order_count"] = conn.get("order_count", 0) + 1
                conn["total_revenue"] = conn.get("total_revenue", 0.0) + amount
                conn["mrr"] = conn.get("mrr", 0.0) + amount
                if conn["order_count"] > 0:
                    conn["avg_order_value"] = round(conn["total_revenue"] / conn["order_count"], 2)
            elif event in ["subscription.not_renew", "subscription.disable"]:
                _churn_events[(uid, plat)] = _churn_events.get((uid, plat), 0) + 1
                conn["churn_rate_pct"] = round(min(conn.get("churn_rate_pct", 0.0) + 0.5, 100.0), 2)
            elif event == "refund.processed":
                conn["total_revenue"] = max(0.0, conn.get("total_revenue", 0.0) - amount)
            conn["synced_at"] = datetime.now(timezone.utc).isoformat()

    return {"status": "processed", "event": event}

def _stripe_signature_ok(raw_body: bytes, header: Optional[str], secret: str, tolerance: int = 300) -> bool:
    """Stripe-Signature: t=<ts>,v1=<hex HMAC-SHA256 of "<ts>.<body>">, within 5 minutes."""
    if not header or not secret:
        return False
    parts = {}
    for item in header.split(","):
        k, _, v = item.partition("=")
        parts.setdefault(k.strip(), []).append(v.strip())
    try:
        ts = int(parts.get("t", ["0"])[0])
    except ValueError:
        return False
    if abs(int(datetime.now(timezone.utc).timestamp()) - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw_body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request, stripe_signature: Optional[str] = Header(None)):
    raw_body = await request.body()
    owners = [key for key, conn in _store_connections.items()
              if key[1] == "stripe" and _stripe_signature_ok(raw_body, stripe_signature, conn.get("webhook_secret") or "")]
    if not owners:
        raise HTTPException(status_code=401, detail="Invalid signature")
    try: payload = json.loads(raw_body.decode("utf-8"))
    except Exception: raise HTTPException(status_code=400, detail="Malformed JSON")

    event_type = payload.get("type", "")
    data_obj = payload.get("data", {}).get("object", {})
    amount = float(data_obj.get("amount", 0)) / 100.0

    logger.info(f"Stripe webhook: event={event_type}, amount={amount}")

    for (uid, plat) in owners:
        conn = _store_connections[(uid, plat)]
        if True:
            if event_type in ["payment_intent.succeeded", "charge.succeeded"]:
                conn["order_count"] = conn.get("order_count", 0) + 1
                conn["total_revenue"] = conn.get("total_revenue", 0.0) + amount
                if conn["order_count"] > 0:
                    conn["avg_order_value"] = round(conn["total_revenue"] / conn["order_count"], 2)
            elif event_type in ["customer.subscription.deleted", "invoice.payment_failed"]:
                _churn_events[(uid, plat)] = _churn_events.get((uid, plat), 0) + 1
                conn["churn_rate_pct"] = round(min(conn.get("churn_rate_pct", 0.0) + 0.4, 100.0), 2)
            elif event_type == "charge.refunded":
                conn["total_revenue"] = max(0.0, conn.get("total_revenue", 0.0) - amount)
            conn["synced_at"] = datetime.now(timezone.utc).isoformat()

    return {"status": "processed", "event": event_type}
