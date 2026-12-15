import uuid

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework import serializers

from core.models import *


def _serialize_log_history(qs, limit=10):
    items = list(qs)[:limit]
    return [
        {
            "id": entry.id,
            "recall": entry.recall,
            "recorded_at": entry.created_at,
        }
        for entry in items
    ]


def _compute_weekly_adherence(client):
    empty = {
        "has_schedule": False,
        "meals_completed": 0,
        "meals_total": 0,
        "adherence_pct": 0,
        "target_calories": None,
    }
    plans = sorted(
        list(client.mealplan_set.all()),
        key=lambda mp: (getattr(mp, "created_at", None) or getattr(mp, "timestamp", None) or timezone.now(), mp.id),
        reverse=True,
    )
    weekly_ws = None
    for mp in plans[:10]:
        ws = getattr(mp, "weekly_schedule", None)
        if isinstance(ws, dict) and isinstance(ws.get("days"), list) and ws.get("days"):
            weekly_ws = ws
            break
    if weekly_ws is None:
        return empty

    year, week, _ = timezone.now().isocalendar()
    week_key = f"{year}-W{week:02d}"
    completions_root = weekly_ws.get("completions")
    week_completions = completions_root.get(week_key) if isinstance(completions_root, dict) else {}
    if not isinstance(week_completions, dict):
        week_completions = {}

    meals_total = 0
    meals_completed = 0
    for day_obj in weekly_ws.get("days") or []:
        if not isinstance(day_obj, dict):
            continue
        for meal in day_obj.get("meals") or []:
            if not isinstance(meal, dict):
                continue
            meals_total += 1
            mid = meal.get("id") or ""
            if mid and week_completions.get(mid):
                meals_completed += 1

    goals = weekly_ws.get("dashboard_goals")
    target_calories = goals.get("target_calories") if isinstance(goals, dict) else None
    adherence_pct = round((meals_completed / meals_total) * 100) if meals_total else 0
    return {
        "has_schedule": meals_total > 0,
        "meals_completed": meals_completed,
        "meals_total": meals_total,
        "adherence_pct": adherence_pct,
        "target_calories": target_calories,
    }


class ClientSerializer(serializers.ModelSerializer):
    # Write-only: accept a provider's referral code when a patient registers.
    referred_by_code = serializers.CharField(write_only=True, required=False, allow_blank=True)
    dietary_recall = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    exercise_recall = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    collection_finished_at = serializers.DateTimeField(write_only=True, required=False, allow_null=True)
    cardholder_name = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    card_brand = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    card_last_four = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    expiry_month = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    expiry_year = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    billing_street = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    billing_city = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    billing_state = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    billing_zip = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    security_answer = serializers.CharField(write_only=True, required=False, allow_blank=True)

    def validate_security_answer(self, value):
        if value:
            from django.contrib.auth.hashers import make_password
            return make_password(value.strip().lower())
        return value

    def _store_recall_logs(self, instance, dietary_recall=None, exercise_recall=None):
        if dietary_recall is not None and str(dietary_recall).strip():
            DietLog.objects.create(client=instance, recall=str(dietary_recall).strip())
        if exercise_recall is not None and str(exercise_recall).strip():
            ExerciseLog.objects.create(client=instance, recall=str(exercise_recall).strip())

    def _store_collection_finished_at(self, instance, collection_finished_at=None):
        if collection_finished_at:
            latest_assignment = instance.kit_barcode_assignments.order_by("-created_at").first()
            if latest_assignment:
                latest_assignment.collected_at = collection_finished_at
                latest_assignment.save(update_fields=["collected_at", "updated_at"])
                order = getattr(latest_assignment, "order", None)
                if order:
                    collection, _ = KitCollection.objects.get_or_create(
                        order=order,
                        defaults={
                            "user": instance,
                            "kit_barcode": latest_assignment.barcode_number,
                            "status": "COLLECTED",
                        }
                    )
                    collection.collected_at = collection_finished_at
                    collection.save(update_fields=["collected_at", "updated_at"])

    def _clear_legacy_recall_fields(self, instance):
        updated_fields = []
        if hasattr(instance, "dietary_recall"):
            instance.dietary_recall = ""
            updated_fields.append("dietary_recall")
        if hasattr(instance, "exercise_recall"):
            instance.exercise_recall = ""
            updated_fields.append("exercise_recall")
        if updated_fields:
            instance.save(update_fields=updated_fields)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        diet_history = _serialize_log_history(instance.diet_logs.all())
        exercise_history = _serialize_log_history(instance.exercise_logs.all())
        latest_diet_log = diet_history[0] if diet_history else None
        latest_exercise_log = exercise_history[0] if exercise_history else None
        data["dietary_recall"] = latest_diet_log["recall"] if latest_diet_log else ""
        data["exercise_recall"] = latest_exercise_log["recall"] if latest_exercise_log else ""
        data["dietary_recall_created_at"] = latest_diet_log["recorded_at"] if latest_diet_log else None
        data["exercise_recall_created_at"] = latest_exercise_log["recorded_at"] if latest_exercise_log else None
        data["diet_logs"] = diet_history
        data["exercise_logs"] = exercise_history
        
        # Map collection_finished_at from the active order's KitCollection, or fallback to latest assignment
        latest_assignment = instance.kit_barcode_assignments.order_by("-created_at").first()
        collected_at = None
        if latest_assignment and not latest_assignment.barcode_number.startswith("KIT-"):
            order = getattr(latest_assignment, "order", None)
            if order:
                collection = KitCollection.objects.filter(order=order).first()
                if collection and collection.collected_at:
                    collected_at = collection.collected_at
            if not collected_at and latest_assignment.collected_at:
                collected_at = latest_assignment.collected_at
        data["collection_finished_at"] = collected_at.isoformat() if collected_at else None

        # Map payment and billing details from the latest completed/pending PaymentInfo
        latest_payment = instance.payments.order_by("-created_at").first()
        if latest_payment:
            data["cardholder_name"] = latest_payment.cardholder_name
            data["card_brand"] = latest_payment.card_brand
            data["card_last_four"] = latest_payment.card_last_four
            data["expiry_month"] = latest_payment.expiry_month
            data["expiry_year"] = latest_payment.expiry_year
            
            billing_address = getattr(latest_payment, "billing_address", None)
            if billing_address:
                data["billing_street"] = billing_address.street_address
                data["billing_city"] = billing_address.city
                data["billing_state"] = billing_address.state
                data["billing_zip"] = billing_address.zip_code
        else:
            data["cardholder_name"] = ""
            data["card_brand"] = ""
            data["card_last_four"] = ""
            data["expiry_month"] = None
            data["expiry_year"] = None
            data["billing_street"] = ""
            data["billing_city"] = ""
            data["billing_state"] = ""
            data["billing_zip"] = ""
        return data

    def update(self, instance, validated_data):
        cardholder_name = validated_data.pop("cardholder_name", None)
        card_brand = validated_data.pop("card_brand", None)
        card_last_four = validated_data.pop("card_last_four", None)
        expiry_month = validated_data.pop("expiry_month", None)
        expiry_year = validated_data.pop("expiry_year", None)
        billing_street = validated_data.pop("billing_street", None)
        billing_city = validated_data.pop("billing_city", None)
        billing_state = validated_data.pop("billing_state", None)
        billing_zip = validated_data.pop("billing_zip", None)

        client = super().update(instance, validated_data)

        # Update/Create payment info if provided
        if cardholder_name or card_brand or card_last_four:
            payment_info, _ = PaymentInfo.objects.update_or_create(
                client=client,
                defaults={
                    "cardholder_name": cardholder_name or getattr(client.payments.first(), "cardholder_name", ""),
                    "card_last_four": card_last_four or getattr(client.payments.first(), "card_last_four", ""),
                    "card_brand": card_brand or getattr(client.payments.first(), "card_brand", ""),
                    "expiry_month": expiry_month or getattr(client.payments.first(), "expiry_month", 12),
                    "expiry_year": expiry_year or getattr(client.payments.first(), "expiry_year", 2030),
                    "amount": 0.00,
                    "payment_status": "COMPLETED",
                }
            )
            if billing_street or billing_city or billing_state or billing_zip:
                BillingAddress.objects.update_or_create(
                    payment=payment_info,
                    defaults={
                        "street_address": billing_street or "",
                        "city": billing_city or "",
                        "state": billing_state or "",
                        "zip_code": billing_zip or "",
                    }
                )
        return client

    class Meta:
        model = Client
        fields = [
            "id",
            "user",
            "email",
            "first_name",
            "last_name",
            "use_custom_key",
            "type",
            "date_of_birth",
            "gender",
            "height",
            "weight",
            "ethnicity",
            "allergies",
            "dietary_recall",
            "exercise_recall",
            "collection_finished_at",
            "dietary_typicality",
            "dietary_preference_mode",
            "preferred_cuisines",
            "avoided_cuisines",
            "weekly_exercise_routine",
            "exercise_days_per_week",
            "exercise_types",
            "provider_notes",
            "sport",
            "health_conditions",
            "dietary_preferences",
            "fitness_goal",
            "nutritional_goal",
            # Referral system
            "referral_code",
            "referred_by",
            "referred_by_code",
            # Payment fields
            "cardholder_name",
            "card_brand",
            "card_last_four",
            "expiry_month",
            "expiry_year",
            "billing_street",
            "billing_city",
            "billing_state",
            "billing_zip",
            # Security Question fields
            "security_question",
            "security_answer",
        ]
        # NOTE: `user` and `type` are deliberately NOT read-only here. `register()`
        # must be able to set them at creation time (to link the auth.User and to
        # create PROVIDER accounts). Marking them read-only makes DRF silently drop
        # them, producing orphaned Clients with user=None that can never log in.
        # They are instead made immutable on UPDATE — see update() below, which is
        # the path that the privilege-escalation attack used.
        read_only_fields = ["referral_code", "referred_by", "id"]

    def create(self, validated_data):
        referred_by_code = validated_data.pop("referred_by_code", None)
        dietary_recall = validated_data.pop("dietary_recall", None)
        exercise_recall = validated_data.pop("exercise_recall", None)
        collection_finished_at = validated_data.pop("collection_finished_at", None)
        instance = super().create(validated_data)
        self._clear_legacy_recall_fields(instance)
        self._store_recall_logs(instance, dietary_recall=dietary_recall, exercise_recall=exercise_recall)
        self._store_collection_finished_at(instance, collection_finished_at=collection_finished_at)
        if referred_by_code:
            try:
                provider = Client.objects.get(referral_code=referred_by_code.upper())
                instance.referred_by = provider
                instance.save()
            except Client.DoesNotExist:
                pass  # Invalid code — silently ignore
        return instance

    # Fields that may be set when the Client is first created but must never be
    # changed afterwards. `type` was the privilege-escalation vector: PATCHing
    # {"type": "PROVIDER"} on your own record unlocked every other client's data.
    # `user` is the identity link itself — reassigning it is account takeover.
    IMMUTABLE_AFTER_CREATE = ("user", "type")

    def update(self, instance, validated_data):
        for field in self.IMMUTABLE_AFTER_CREATE:
            validated_data.pop(field, None)
        dietary_recall = validated_data.pop("dietary_recall", None)
        exercise_recall = validated_data.pop("exercise_recall", None)
        collection_finished_at = validated_data.pop("collection_finished_at", None)
        instance = super().update(instance, validated_data)
        self._clear_legacy_recall_fields(instance)
        self._store_recall_logs(instance, dietary_recall=dietary_recall, exercise_recall=exercise_recall)
        self._store_collection_finished_at(instance, collection_finished_at=collection_finished_at)
        return instance

class MealPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = MealPlan
        fields = "__all__"


class ExercisePlanSerializer(serializers.ModelSerializer):
    class Meta:
        from core.models import ExercisePlan
        model = ExercisePlan
        fields = "__all__"


class TestKitSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestKit
        fields = "__all__"


class DeliveryEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryEvent
        fields = ["id", "event_type", "title", "description", "timestamp", "is_completed"]


def _serialize_progress(order):
    """Render `Order.progress` as JSON-safe milestones.

    Shared by the list and detail serializers so the app sees one shape, and
    kept out of the model so the model stays free of presentation concerns.
    """
    return [
        {**stage, "timestamp": stage["timestamp"].isoformat() if stage["timestamp"] else None}
        for stage in order.progress
    ]



class KitCollectionSerializer(serializers.ModelSerializer):
    dietary_recall = serializers.CharField(source="diet_log.recall", read_only=True, allow_null=True)
    exercise_recall = serializers.CharField(source="exercise_log.recall", read_only=True, allow_null=True)

    class Meta:
        model = KitCollection
        fields = [
            "id", "user", "order", "kit_barcode", "status", "collected_at",
            "diet_log", "exercise_log", "shipping_event",
            "dietary_recall", "exercise_recall",
            "created_at", "updated_at",
        ]



class OrderSerializer(serializers.ModelSerializer):
    """Used for list views — lightweight."""
    test_kit = serializers.PrimaryKeyRelatedField(read_only=True)
    test_kit_name = serializers.CharField(source="test_kit.name", read_only=True)
    biomarker_count = serializers.IntegerField(source="test_kit.biomarker_count", read_only=True)
    barcode_number = serializers.SerializerMethodField()
    barcode_numbers = serializers.SerializerMethodField()
    tracking_number = serializers.CharField(source="forward_tracking_number", read_only=True)
    kit_barcode = serializers.SerializerMethodField()
    collection_status = serializers.SerializerMethodField()
    diet_log_id = serializers.SerializerMethodField()
    exercise_log_id = serializers.SerializerMethodField()
    shipping_event_id = serializers.SerializerMethodField()
    result_info = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    progress = serializers.SerializerMethodField()

    def get_barcode_numbers(self, obj):
        return [
            a.barcode_number for a in obj.barcode_assignments.all()
            if not (a.barcode_number.startswith("KIT-") or a.barcode_number == obj.order_number)
        ]

    def get_barcode_number(self, obj):
        assignment = getattr(obj, "barcode_assignment", None)
        barcode = assignment.barcode_number if assignment else None
        if barcode and (barcode.startswith("KIT-") or barcode == obj.order_number):
            return None
        return barcode

    def _collection(self, obj):
        return getattr(obj, "kit_collection", None)

    def get_kit_barcode(self, obj):
        collection = self._collection(obj)
        if collection and collection.kit_barcode:
            barcode = collection.kit_barcode
            if not (barcode.startswith("KIT-") or barcode == obj.order_number):
                return barcode
        assignment = getattr(obj, "barcode_assignment", None)
        barcode = assignment.barcode_number if assignment else None
        if barcode and (barcode.startswith("KIT-") or barcode == obj.order_number):
            return None
        return barcode

    def get_collection_status(self, obj):
        collection = self._collection(obj)
        return collection.status if collection else None

    def get_diet_log_id(self, obj):
        collection = self._collection(obj)
        return collection.diet_log_id if collection else None

    def get_exercise_log_id(self, obj):
        collection = self._collection(obj)
        return collection.exercise_log_id if collection else None

    def get_shipping_event_id(self, obj):
        collection = self._collection(obj)
        return collection.shipping_event_id if collection else None

    def get_result_info(self, obj):
        collection = self._collection(obj)
        if not collection or not collection.kit_barcode:
            return None
        test = BiomarkerTest.objects.filter(barcode_assignment__barcode_number=collection.kit_barcode).first()
        if test:
            # We can return test recorded time or status
            return f"Results loaded successfully."
        return None

    def get_progress(self, obj):
        return _serialize_progress(obj)

    class Meta:
        model = Order
        fields = [
            "id", "client", "test_kit", "test_kit_name", "biomarker_count", "barcode_number", "barcode_numbers",
            "kit_barcode", "collection_status", "diet_log_id", "exercise_log_id", "shipping_event_id", "result_info",
            "order_number", "order_date", "status", "status_display", "progress",
            "forward_tracking_number", "return_tracking_number", "tracking_number",
            "created_at", "updated_at",
        ]


class OrderDetailSerializer(serializers.ModelSerializer):
    """Used for detail views — includes nested kit and delivery events."""
    test_kit = TestKitSerializer(read_only=True)
    delivery_events = DeliveryEventSerializer(many=True, read_only=True)
    barcode_number = serializers.SerializerMethodField()
    barcode_numbers = serializers.SerializerMethodField()
    tracking_number = serializers.CharField(source="forward_tracking_number", read_only=True)
    kit_barcode = serializers.SerializerMethodField()
    collection_status = serializers.SerializerMethodField()
    diet_log_id = serializers.SerializerMethodField()
    exercise_log_id = serializers.SerializerMethodField()
    shipping_event_id = serializers.SerializerMethodField()
    result_info = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    progress = serializers.SerializerMethodField()

    def get_barcode_numbers(self, obj):
        return [
            a.barcode_number for a in obj.barcode_assignments.all()
            if not (a.barcode_number.startswith("KIT-") or a.barcode_number == obj.order_number)
        ]

    def get_barcode_number(self, obj):
        assignment = getattr(obj, "barcode_assignment", None)
        barcode = assignment.barcode_number if assignment else None
        if barcode and (barcode.startswith("KIT-") or barcode == obj.order_number):
            return None
        return barcode

    def _collection(self, obj):
        return getattr(obj, "kit_collection", None)

    def get_kit_barcode(self, obj):
        collection = self._collection(obj)
        if collection and collection.kit_barcode:
            barcode = collection.kit_barcode
            if not (barcode.startswith("KIT-") or barcode == obj.order_number):
                return barcode
        assignment = getattr(obj, "barcode_assignment", None)
        barcode = assignment.barcode_number if assignment else None
        if barcode and (barcode.startswith("KIT-") or barcode == obj.order_number):
            return None
        return barcode

    def get_collection_status(self, obj):
        collection = self._collection(obj)
        return collection.status if collection else None

    def get_diet_log_id(self, obj):
        collection = self._collection(obj)
        return collection.diet_log_id if collection else None

    def get_exercise_log_id(self, obj):
        collection = self._collection(obj)
        return collection.exercise_log_id if collection else None

    def get_shipping_event_id(self, obj):
        collection = self._collection(obj)
        return collection.shipping_event_id if collection else None

    def get_result_info(self, obj):
        collection = self._collection(obj)
        if not collection or not collection.kit_barcode:
            return None
        from core.models import BiomarkerTest
        test = BiomarkerTest.objects.filter(barcode_assignment__barcode_number=collection.kit_barcode).first()
        if test:
            return f"Results loaded successfully."
        return None

    def get_progress(self, obj):
        return _serialize_progress(obj)

    class Meta:
        model = Order
        fields = [
            "id", "client", "test_kit", "barcode_number", "barcode_numbers", "kit_barcode", "collection_status",
            "diet_log_id", "exercise_log_id", "shipping_event_id", "result_info", "order_number", "order_date",
            "status", "status_display", "progress",
            "forward_tracking_number", "return_tracking_number", "tracking_number", "delivery_events",
            "created_at", "updated_at",
        ]


class OrderCreateSerializer(serializers.ModelSerializer):
    """Used for creating orders."""

    client = serializers.PrimaryKeyRelatedField(queryset=Client.objects.all(), required=False)
    client_id = serializers.IntegerField(write_only=True, required=False)
    test_kit = serializers.PrimaryKeyRelatedField(queryset=TestKit.objects.all(), required=False)
    test_kit_id = serializers.IntegerField(write_only=True, required=False)
    test_kit_name = serializers.CharField(write_only=True, required=False, allow_blank=True)
    barcode_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    kit_codes = serializers.ListField(child=serializers.CharField(), write_only=True, required=False)
    tracking_number = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = Order
        fields = [
            "client", "client_id", "test_kit", "test_kit_id",
            "test_kit_name", "barcode_number", "kit_codes", "order_number", "tracking_number",
            "forward_tracking_number", "return_tracking_number",
        ]
        extra_kwargs = {
            "order_number": {"required": False, "allow_blank": True},
            "forward_tracking_number": {"required": False, "allow_blank": True},
            "return_tracking_number": {"required": False, "allow_blank": True},
        }

    def validate(self, attrs):
        client = attrs.get("client")
        test_kit = attrs.get("test_kit")
        client_id = attrs.pop("client_id", None)
        test_kit_id = attrs.pop("test_kit_id", None)
        kit_codes = attrs.get("kit_codes") or []

        if client is None and client_id is not None:
            client = Client.objects.filter(pk=client_id).first()
            if not client:
                raise serializers.ValidationError({"client_id": "Client not found."})
            attrs["client"] = client

        if test_kit is None and test_kit_id is not None:
            test_kit = TestKit.objects.filter(pk=test_kit_id).first()
            if not test_kit:
                raise serializers.ValidationError({"test_kit_id": "Test kit not found."})
            attrs["test_kit"] = test_kit

        barcode_number = str(attrs.get("barcode_number", "")).strip()
        if not barcode_number and kit_codes:
            barcode_number = str(kit_codes[0]).strip()
            attrs["barcode_number"] = barcode_number

        if not attrs.get("forward_tracking_number"):
            legacy_tracking_number = str(attrs.get("tracking_number", "")).strip()
            if legacy_tracking_number:
                attrs["forward_tracking_number"] = legacy_tracking_number

        if not attrs.get("test_kit"):
            barcode_assignment = None
            if barcode_number:
                barcode_assignment = KitBarcodeAssignment.objects.select_related("test_kit").filter(
                    barcode_number=barcode_number
                ).first()

            if barcode_assignment:
                attrs["test_kit"] = barcode_assignment.test_kit
            else:
                test_kit_name = str(attrs.pop("test_kit_name", "") or "").strip()
                if test_kit_name:
                    test_kit = TestKit.objects.filter(name__iexact=test_kit_name).first()
                    if test_kit:
                        attrs["test_kit"] = test_kit

        if not attrs.get("client"):
            raise serializers.ValidationError({"client": "Client is required."})
        if not attrs.get("test_kit"):
            raise serializers.ValidationError({"test_kit": "Test kit is required."})
        return attrs

    def create(self, validated_data):
        validated_data.pop("client_id", None)
        validated_data.pop("test_kit_id", None)
        kit_codes = validated_data.pop("kit_codes", [])
        barcode_number = (validated_data.pop("barcode_number", "") or "").strip()
        if not barcode_number and kit_codes:
            barcode_number = str(kit_codes[0]).strip()

        forward_tracking_number = validated_data.pop("forward_tracking_number", "") or validated_data.pop("tracking_number", "")
        return_tracking_number = validated_data.pop("return_tracking_number", "")

        order = Order.objects.create(
            client=validated_data["client"],
            test_kit=validated_data["test_kit"],
            order_number=validated_data.get("order_number") or uuid.uuid4().hex[:14],
            forward_tracking_number=forward_tracking_number,
            return_tracking_number=return_tracking_number,
        )

        if barcode_number:
            assignment = KitBarcodeAssignment.objects.filter(barcode_number=barcode_number).first()
            if assignment:
                assignment.order = order
                assignment.client = validated_data["client"]
                assignment.save(update_fields=["order", "client", "updated_at"])

        for code in kit_codes:
            code_str = str(code).strip()
            if code_str != barcode_number:
                assignment = KitBarcodeAssignment.objects.filter(barcode_number=code_str).first()
                if assignment:
                    assignment.order = order
                    assignment.client = validated_data["client"]
                    assignment.save(update_fields=["order", "client", "updated_at"])

        return order


# ── Checkout / Payment ──────────────────────────────────────────────────


class BillingAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = BillingAddress
        fields = ["street_address", "city", "state", "zip_code"]


class PaymentInfoSerializer(serializers.ModelSerializer):
    billing_address = BillingAddressSerializer(read_only=True)

    class Meta:
        model = PaymentInfo
        fields = [
            "id", "cardholder_name", "card_last_four", "card_brand",
            "expiry_month", "expiry_year", "payment_method",
            "payment_status", "amount", "created_at", "billing_address",
        ]


class CheckoutRequestSerializer(serializers.Serializer):
    """Accepts the full checkout form data from the UI."""
    # who is paying
    client_id = serializers.IntegerField()
    test_kit_id = serializers.IntegerField()

    # card info
    cardholder_name = serializers.CharField(max_length=200)
    card_number = serializers.CharField(max_length=19, help_text="Full card number (will NOT be stored)")
    expiry_date = serializers.CharField(max_length=7, help_text="MM/YY format")
    cvv = serializers.CharField(max_length=4, help_text="CVV (will NOT be stored)")

    # billing address
    street_address = serializers.CharField(max_length=300)
    city = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    zip_code = serializers.CharField(max_length=20)


class PurchaseDetailSerializer(serializers.ModelSerializer):
    """Returns full purchase detail with nested payment, billing, and order."""
    payment = PaymentInfoSerializer(read_only=True)
    test_kit = TestKitSerializer(read_only=True)
    order = OrderDetailSerializer(read_only=True)

    class Meta:
        model = Purchase
        fields = [
            "id", "client", "test_kit", "payment", "order",
            "status", "created_at", "updated_at",
        ]


# ── Biomarkers & Dashboard ──────────────────────────────────────────────


class BiomarkerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Biomarker
        fields = [
            "id", "name", "category",
            "range_min", "range_max", "optimal_min", "optimal_max", "unit",
            "additional_information",
        ]


class BiomarkerResultSerializer(serializers.ModelSerializer):
    biomarker_name = serializers.CharField(source="biomarker.name", read_only=True)
    additional_information = serializers.JSONField(source="biomarker.additional_information", read_only=True)
    unit = serializers.CharField(source="biomarker.unit", read_only=True)
    category = serializers.CharField(source="biomarker.category", read_only=True)
    normal_range = serializers.SerializerMethodField()

    class Meta:
        model = BiomarkerResult
        fields = [
            "id", "biomarker", "biomarker_name", "additional_information", "category",
            "value", "unit", "status", "normal_range",
        ]

    def get_normal_range(self, obj):
        bm = obj.biomarker
        return f"Normal: {bm.range_min}-{bm.range_max}"


class BiomarkerReportSerializer(serializers.ModelSerializer):
    parsed_report = serializers.SerializerMethodField()

    class Meta:
        model = BiomarkerReport
        fields = ["primary_id", "report", "parsed_report", "created_at", "client", "test_ids"]

    def get_parsed_report(self, obj):
        from api.biomarker_report_formatter import parse_biomarker_report_html
        return parse_biomarker_report_html(obj.report or "")


class BiomarkerTestSerializer(serializers.ModelSerializer):
    """Lightweight list serializer for biomarker tests."""
    # 1. Change this to a SerializerMethodField
    result_count = serializers.SerializerMethodField()

    class Meta:
        model = BiomarkerTest
        # You can keep "data" out of fields if you don't want to expose the raw array
        fields = ["id", "client", "recorded_at", "result_count", "created_at"]

    # 2. Add the method to calculate the length
    def get_result_count(self, obj):
        # 1. Fallback to an empty dict if obj.data is completely null
        data_dict = obj.data or {}
        
        # 2. Extract the 'result' key, fallback to an empty list if it doesn't exist
        results_array = data_dict.get('result', [])
        
        # 3. Check if it's a valid list and return its length
        if isinstance(results_array, list):
            return len(results_array)
        
        return 0


class BiomarkerTestDetailSerializer(serializers.ModelSerializer):
    """Detail serializer with nested results."""
    results = BiomarkerResultSerializer(many=True, read_only=True)
    kit_name = serializers.SerializerMethodField()
    barcode_number = serializers.SerializerMethodField()
    data = serializers.SerializerMethodField()

    class Meta:
        model = BiomarkerTest
        fields = ["id", "client", "recorded_at", "results", "created_at", "kit_name", "barcode_number", "data"]

    def get_kit_name(self, obj):
        if obj.barcode_assignment and obj.barcode_assignment.test_kit:
            return obj.barcode_assignment.test_kit.name
        return None

    def get_barcode_number(self, obj):
        if obj.barcode_assignment:
            return obj.barcode_assignment.barcode_number
        return None

    def get_data(self, obj):
        if not obj.data or "result" not in obj.data:
            return obj.data
        
        # Extract biomarker IDs from the raw JSON result
        result_list = obj.data["result"]
        biomarker_ids = [r["biomarker"] for r in result_list if "biomarker" in r]
        
        # Query Biomarkers
        biomarkers = {
            bm.id: {"name": bm.name, "additional_information": bm.additional_information}
            for bm in Biomarker.objects.filter(id__in=biomarker_ids)
        }
        
        # Augment raw JSON result with name and additional_information
        augmented_result = []
        for r in result_list:
            item = r.copy()
            bm_id = r.get("biomarker")
            if bm_id in biomarkers:
                item["biomarker_name"] = biomarkers[bm_id]["name"]
                item["additional_information"] = biomarkers[bm_id]["additional_information"]
            augmented_result.append(item)
            
        return {"result": augmented_result}


class ClientPaymentHistorySerializer(serializers.ModelSerializer):
    """Payment info with billing address for query endpoints."""
    billing_address = BillingAddressSerializer(read_only=True)

    class Meta:
        model = PaymentInfo
        fields = [
            "id", "cardholder_name", "card_last_four", "card_brand",
            "expiry_month", "expiry_year", "payment_method",
            "payment_status", "amount", "billing_address", "created_at",
        ]


class ProviderPatientSerializer(serializers.ModelSerializer):
    """Compact patient profile for the provider dashboard patient list."""
    full_name = serializers.SerializerMethodField()
    latest_test_date = serializers.SerializerMethodField()
    total_orders = serializers.SerializerMethodField()
    dietary_recall = serializers.SerializerMethodField()
    exercise_recall = serializers.SerializerMethodField()
    dietary_recall_created_at = serializers.SerializerMethodField()
    exercise_recall_created_at = serializers.SerializerMethodField()
    diet_logs = serializers.SerializerMethodField()
    exercise_logs = serializers.SerializerMethodField()
    weekly_adherence = serializers.SerializerMethodField()
    notes_count = serializers.SerializerMethodField()

    class Meta:
        model = Client
        fields = [
            "id",
            "email",
            "full_name",
            "first_name",
            "last_name",
            "date_of_birth",
            "gender",
            "height",
            "weight",
            "ethnicity",
            "health_conditions",
            "dietary_preferences",
            "dietary_recall",
            "exercise_recall",
            "dietary_recall_created_at",
            "exercise_recall_created_at",
            "diet_logs",
            "exercise_logs",
            "weekly_adherence",
            "dietary_typicality",
            "dietary_preference_mode",
            "preferred_cuisines",
            "avoided_cuisines",
            "weekly_exercise_routine",
            "exercise_days_per_week",
            "exercise_types",
            "provider_notes",
            "fitness_goal",
            "created_at",
            "latest_test_date",
            "total_orders",
            "notes_count",
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip() or obj.email

    def get_latest_test_date(self, obj):
        test = obj.biomarker_tests.order_by("-recorded_at").first()
        return test.recorded_at if test else None

    def get_total_orders(self, obj):
        return obj.orders.count()

    def get_dietary_recall(self, obj):
        items = list(obj.diet_logs.all())[:1]
        return items[0].recall if items else ""

    def get_exercise_recall(self, obj):
        items = list(obj.exercise_logs.all())[:1]
        return items[0].recall if items else ""

    def get_dietary_recall_created_at(self, obj):
        items = list(obj.diet_logs.all())[:1]
        return items[0].recorded_at if items else None

    def get_exercise_recall_created_at(self, obj):
        items = list(obj.exercise_logs.all())[:1]
        return items[0].recorded_at if items else None

    def get_diet_logs(self, obj):
        return _serialize_log_history(obj.diet_logs.all())

    def get_exercise_logs(self, obj):
        return _serialize_log_history(obj.exercise_logs.all())

    def get_weekly_adherence(self, obj):
        return _compute_weekly_adherence(obj)

    def get_notes_count(self, obj):
        return sum(
            1 for note in obj.clinical_notes.all()
            if obj.referred_by_id is None or note.provider_id == obj.referred_by_id
        )


class ProviderNoteSerializer(serializers.ModelSerializer):
    patient_name = serializers.SerializerMethodField()

    class Meta:
        model = ProviderNote
        fields = [
            "id",
            "provider",
            "patient",
            "patient_name",
            "title",
            "content",
            "category",
            "pinned",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "provider", "patient_name", "created_at", "updated_at"]

    def get_patient_name(self, obj):
        if not obj.patient:
            return None
        return f"{obj.patient.first_name} {obj.patient.last_name}".strip() or obj.patient.email

    def validate_content(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Note content cannot be empty.")
        return cleaned


class ShippingAddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShippingAddress
        fields = ["id", "client", "label", "street_address", "city", "state", "zip_code", "country", "is_default", "created_at"]


class RecommendationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Recommendation
        fields = [
            "id",
            "client",
            "biomarker_test",
            "text",
            "dietary_draft",
            "exercise_draft",
            "doctor_feedback",
            "doctor_notes",
            "dietary_final",
            "exercise_final",
            "status",
            "approved_by",
            "approved_at",
            "created_at",
            "updated_at",
        ]


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "title", "body", "kind", "is_read", "read_at", "created_at"]
        read_only_fields = fields





