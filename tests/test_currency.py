import pandas as pd
import shutil
import subprocess

from backend.services.currency import currency_for_column, format_currency, monetary_columns
from backend.services.csv_analyzer import analyze_file
from backend.services.insights import generate_insights


def test_currency_formatter_uses_indian_grouping_without_changing_value():
    value = 10624913
    assert format_currency(value, "INR") == "₹1,06,24,913.00"
    assert format_currency(9453.61, "INR") == "₹9,453.61"
    assert value == 10624913
    assert format_currency(10624913, "USD") == "$10,624,913.00"
    assert format_currency(1500, "EUR") == "€1,500.00"
    assert format_currency(1500, "GBP") == "£1,500.00"
    assert format_currency(1500, "AED") == "AED 1,500.00"
    assert format_currency(1500, None) == "1,500.00"


def test_currency_detection_is_per_monetary_column_and_unknown_is_neutral():
    frame = pd.DataFrame({"Revenue INR": [1500, 2200], "Costs EUR": [5, 8], "Customer ID": [11251, 11252]})
    assert currency_for_column("Revenue INR", frame["Revenue INR"]) == "INR"
    assert currency_for_column("Costs EUR", frame["Costs EUR"]) == "EUR"
    assert currency_for_column("Revenue", frame["Revenue INR"]) is None
    assert monetary_columns({"revenue": "Revenue INR", "price": "Costs EUR", "profit": None, "id": "Customer ID"}) == ["Revenue INR", "Costs EUR"]


def test_analysis_currency_metadata_is_dataset_local_and_source_values_unchanged(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    first.write_text("Revenue INR,Quantity,Customer ID\n10624913,2,11251\n1500,4,11252\n", encoding="utf-8")
    second.write_text("Revenue,Quantity,Customer ID\n10624913,2,11251\n1500,4,11252\n", encoding="utf-8")
    first_analysis = analyze_file(first)
    second_analysis = analyze_file(second)
    assert first_analysis["metadata"]["currency_by_column"]["Revenue INR"] == "INR"
    assert second_analysis["metadata"]["currency_by_column"]["Revenue"] is None
    assert first_analysis["statistics"]["numeric"]["Revenue INR"]["sum"] == 10626413
    assert second_analysis["statistics"]["numeric"]["Revenue"]["sum"] == 10626413
    assert first.read_text(encoding="utf-8").endswith("10624913,2,11251\n1500,4,11252\n")


def test_currency_choice_persists_per_dataset(client):
    uploaded = client.post("/api/datasets/upload", files={"file": ("revenue.csv", b"Sales,Customer ID\n1500,11251\n2200,11252\n", "text/csv")})
    first_id = uploaded.json()["dataset"]["id"]
    saved = client.post(f"/api/datasets/{first_id}/currency", json={"currency_by_column": {"Sales": "INR"}})
    assert saved.status_code == 200
    assert client.get(f"/api/datasets/{first_id}/analysis").json()["data"]["metadata"]["currency_by_column"]["Sales"] == "INR"

    second = client.post("/api/datasets/upload", files={"file": ("other.csv", b"Sales,Customer ID\n10,11251\n20,11252\n", "text/csv")})
    second_id = second.json()["dataset"]["id"]
    assert client.get(f"/api/datasets/{second_id}/analysis").json()["data"]["metadata"]["currency_by_column"]["Sales"] is None


def test_named_diwali_dataset_is_established_as_inr(client):
    uploaded = client.post(
        "/api/datasets/upload",
        files={"file": ("Diwali_Sales_Data.csv", b"Amount,Age,Quantity,User_ID\n1500,17,2,11251\n2000,18,3,11252\n", "text/csv")},
    )
    dataset_id = uploaded.json()["dataset"]["id"]
    analysis = client.get(f"/api/datasets/{dataset_id}/analysis").json()["data"]
    assert analysis["metadata"]["currency_by_column"]["Amount"] == "INR"
    assert analysis["kpis"][0]["value"] == 2  # row count stays an integer
    assert next(k for k in analysis["kpis"] if k["label"] == "Total Revenue")["format"] == "number"


def test_revenue_insights_use_known_currency():
    analysis = {
        "metadata": {"row_count": 2, "column_count": 1, "currency_by_column": {"Revenue": "INR"}},
        "quality": {}, "semantics": {"revenue": "Revenue"}, "correlations": [],
        "statistics": {"numeric": {"Revenue": {"count": 2, "min": 1500, "max": 2000, "mean": 1750, "median": 1750, "sum": 3500}}},
    }
    insights = generate_insights(analysis)["insights"]
    assert any(item["title"] == "Total Revenue" and "₹3,500.00" in item["message"] for item in insights)
    assert any(item["title"] == "Average Revenue" and "₹1,750.00" in item["message"] for item in insights)


def test_dashboard_renders_counts_and_preview_values_with_column_context():
    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("Node.js is unavailable for the frontend runtime check")
    script = r'''const fs=require("fs"),vm=require("vm");
const elements={};
function el(id){return elements[id]||(elements[id]={innerHTML:"",textContent:"",addEventListener(){},style:{setProperty(){}},querySelector(){return {textContent:"",style:{setProperty(){}}}}});}
const analysis={metadata:{row_count:1480,column_count:38,encoding:"utf-8",delimiter:",",monetary_columns:["Amount"],currency_by_column:{Amount:"INR"}},quality:{total_missing:57,duplicate_rows:7},columns:[],semantics:{revenue:"Amount"},correlations:[],statistics:{},kpis:[{label:"Total Rows",value:1480},{label:"Total Columns",value:38},{label:"Missing Values",value:57},{label:"Duplicate Rows",value:7},{label:"Total Revenue",column:"Amount",value:9627379,format:"currency",currency_code:"INR"},{label:"Average Revenue",column:"Amount",value:6504.99,format:"currency",currency_code:"INR"}]};
const document={getElementById:el,addEventListener(){},querySelector(){return el("ring")}};
const window={App:{state:{currentDatasetId:1,currentAnalysis:analysis},escapeHtml:v=>String(v),charts:{formatCurrency:(v,c)=>new Intl.NumberFormat(c==="INR"?"en-IN":"en-US",{style:"currency",currency:c,minimumFractionDigits:2,maximumFractionDigits:2}).format(v)},api:{get:()=>Promise.resolve({headers:["Amount","ID","Age","Quantity"],rows:[{index:0,cells:[1500,11251,17,4]}],total_rows:1,offset:0,limit:15,has_more:false})}}};
vm.runInNewContext(fs.readFileSync("frontend/js/dashboard.js","utf8"),{window,document,console,isNaN,Math,Promise});
window.App.dashboard.renderOverview();window.App.dashboard.renderPreview();
setImmediate(()=>{const k=el("kpi-grid").innerHTML,p=el("preview-table-wrap").innerHTML;const revenue=new Intl.NumberFormat(undefined,{maximumFractionDigits:2}).format(9627379);for(const value of ["1,480","38","57","7",revenue,"6,504.99"])if(!k.includes(value))throw Error("KPI output missing "+value+" in "+k);if(/[\$₹€£]|USD|INR|AED/.test(k))throw Error("Currency marker found in Overview KPI output");for(const value of ["₹1,500.00","11251","17","4"])if(!p.includes(value))throw Error("Preview output missing "+value);if((p.match(/₹/g)||[]).length!==1)throw Error("Non-monetary preview cell received currency");console.log("Dashboard KPI and preview render output verified");});'''
    result = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Dashboard KPI and preview render output verified" in result.stdout
