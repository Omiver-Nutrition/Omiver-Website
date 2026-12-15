from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"),
    # meal plan & weekly schedule api
    path("mealPlan", views.meal_plan, name="meal_plan"),
    path("mealPlan/generate/<int:client_id>",views.generate_mealPlan,name="generate_mealPlan"),
    path("mealPlan/<int:pk>/update-items", views.update_meal_plan_items, name="update_meal_plan_items"),
    path("mealPlan/<int:pk>/reprompt", views.reprompt_meal_item, name="reprompt_meal_item"),
    path("exercise-plans", views.list_exercise_plans, name="list_exercise_plans"),
    path("schedule", views.get_schedule, name="get_schedule"),
    path("schedule/generate", views.generate_schedule, name="generate_schedule"),
    path("schedule/completion", views.update_schedule_completion, name="update_schedule_completion"),
    # client api
    path("client", views.create_client, name="create_client"),
    path("client/<int:pk>", views.client_handler, name="client_handler"),
    # account api
    path("register", views.register, name="register"),
    path("check_email", views.check_email, name="check_email"),
    path("validate_referral_code", views.validate_referral_code, name="validate_referral_code"),
    path("verify-kit-code", views.verify_kit_code, name="verify_kit_code"),
    path("barcode/lookup", views.lookup_barcode, name="lookup_barcode"),
    path("barcode/link", views.link_barcode_assignment, name="link_barcode_assignment"),
    path("barcode/unlink", views.unlink_barcode_assignment, name="unlink_barcode_assignment"),
    path("barcode/collect", views.mark_barcode_collected, name="mark_barcode_collected"),
    path("barcode/assign", views.create_barcode_assignment, name="create_barcode_assignment"),
    path("login", views.login_handler, name="login"),
    path("logout", views.logout_handler, name="logout"),
    path("verify-token", views.verify_token_handler, name="verify_token"),
    # password reset & change via API for SPA
    path("change-password", views.change_password, name="change_password"),
    path("password-reset", views.password_reset_request, name="password_reset_request"),
    path("password-reset/confirm", views.password_reset_confirm, name="password_reset_confirm"),
    path("password-recovery/send-temp-password", views.send_temporary_password, name="send_temporary_password"),
    path("password-recovery/reset-with-temp-password", views.reset_password_with_temp_password, name="reset_password_with_temp_password"),
    # test kits
    path("kits", views.list_kits, name="list_kits"),
    # orders & shipping tracking
    path("orders", views.list_orders, name="list_orders"),
    path("orders/export/csv", views.export_orders_csv, name="export_orders_csv"),
    path("orders/create", views.create_order, name="create_order"),
    path("orders/track", views.track_order, name="track_order"),
    path("orders/<int:pk>", views.order_detail, name="order_detail"),
    path("orders/<int:pk>/status", views.update_order_status, name="update_order_status"),
    # checkout & purchases
    path("checkout", views.checkout, name="checkout"),
    path("create-payment-intent", views.create_payment_intent, name="create_payment_intent"),
    path("complimentary-order", views.create_complimentary_order, name="complimentary_order"),
    path("confirm-payment", views.confirm_payment, name="confirm_payment"),
    path("stripe-webhook", views.stripe_webhook, name="stripe_webhook"),

    path("shipping-addresses", views.list_shipping_addresses, name="list_shipping_addresses"),
    path("shipping-address", views.default_shipping_address, name="default_shipping_address"),

    path("purchases", views.purchase_history, name="purchase_history"),
    path("purchases/<int:pk>", views.purchase_detail, name="purchase_detail"),
    # biomarkers & dashboard
    path("biomarkers", views.list_biomarkers, name="list_biomarkers"),
    path("biomarker-tests", views.list_biomarker_tests, name="list_biomarker_tests"),
    path("biomarker-reports", views.list_biomarker_reports, name="list_biomarker_reports"),
    path("biomarker-reports/generate", views.generate_biomarker_report_api, name="generate_biomarker_report"),
    path("biomarker-tests/<int:pk>", views.biomarker_test_detail, name="biomarker_test_detail"),
    path("dashboard", views.client_dashboard, name="client_dashboard"),
    path("payments", views.client_payments, name="client_payments"),
    path("memberships", views.client_memberships, name="client_memberships"),
    # provider
    path("provider/referral-link", views.get_referral_link, name="get_referral_link"),
    path("provider/patients", views.get_provider_patients, name="get_provider_patients"),
    path("provider/notes", views.provider_notes_collection, name="provider_notes_collection"),
    path("provider/notes/<int:pk>", views.provider_note_detail, name="provider_note_detail"),
    # recommendations & AI draft workflow
    path("recommendations", views.get_recommendations, name="get_recommendations"),
    path("recommendations/<int:pk>/pdf", views.download_recommendation_pdf, name="download_recommendation_pdf"),
    path("recommendations/<int:pk>/feedback", views.submit_doctor_feedback_api, name="submit_doctor_feedback_api"),
    path("recommendations/<int:pk>/approve", views.approve_recommendation_api, name="approve_recommendation_api"),
    path("recommendations/generate", views.generate_recommendation_draft_api, name="generate_recommendation_draft_api"),
    path("ai/chat", views.ai_chat_api, name="ai_chat_api"),
    path("ai/plan", views.generate_ai_plan_api, name="generate_ai_plan_api"),
    path("biomarker-reports/<int:pk>/pdf", views.download_biomarker_report_pdf, name="download_biomarker_report_pdf"),
    # pricing
    path("pricing/tiers", views.get_all_pricing_tiers, name="get_all_pricing_tiers"),
    path("pricing/tiers/<int:kit_id>", views.get_kit_pricing_tiers, name="get_kit_pricing_tiers"),

    # commissions (removed)

    # KitCollection Endpoints & Step-by-step APIs
    path("collection/progress", views.collection_progress, name="collection_progress"),
    path("collection/step1-link", views.collection_step1_link, name="collection_step1_link"),
    path("collection/step2-collect", views.collection_step2_collect, name="collection_step2_collect"),
    path("collection/step2-pouch", views.collection_step2_pouch, name="collection_step2_pouch"),
    path("collection/step3-prepare", views.collection_step3_prepare, name="collection_step3_prepare"),
    path("collection/step4-ship", views.collection_step4_ship, name="collection_step4_ship"),
    path("collection/<int:order_id>", views.get_kit_collection, name="get_kit_collection"),
    path("collection/scan", views.collection_scan, name="collection_scan"),
    path("collection/log", views.collection_log, name="collection_log"),
    path("collection/confirm", views.collection_confirm, name="collection_confirm"),
    path("collection/ship", views.collection_ship_return, name="collection_ship_return"),

    # Vendor Endpoints
    path("vendor/receive", views.vendor_receive_kit, name="vendor_receive_kit"),
    path("vendor/finish", views.vendor_finish_kit, name="vendor_finish_kit"),
    path("notifications", views.list_notifications, name="list_notifications"),
    path("notifications/<int:pk>/read", views.mark_notification_read, name="mark_notification_read"),
    path("notifications/read-all", views.mark_all_notifications_read, name="mark_all_notifications_read"),

]
