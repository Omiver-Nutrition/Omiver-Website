from django.db import models
from django.utils import timezone
from datetime import datetime, timedelta
import uuid
from decimal import Decimal
from .fields import (
    EncryptedCharField, EncryptedTextField, EncryptedIntegerField,
    EncryptedFloatField, EncryptedDateField
)


class Biomarker(models.Model):
    CATEGORY_CHOICES = [
        ("METABOLIC", "Metabolic Health"),
        ("CARDIOVASCULAR", "Cardiovascular Health"),
        ("INFLAMMATION", "Inflammation"),
        ("HORMONAL", "Hormonal Health"),
        ("LIVER", "Liver Health"),
        ("KIDNEY", "Kidney Health"),
        ("THYROID", "Thyroid Health"),
        ("OTHER", "Other"),
    ]

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255, unique=True, db_index=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="OTHER")
    range_min = models.FloatField(help_text="Normal range lower bound")
    range_max = models.FloatField(help_text="Normal range upper bound")
    optimal_min = models.FloatField(null=True, blank=True, help_text="Optimal range lower bound")
    optimal_max = models.FloatField(null=True, blank=True, help_text="Optimal range upper bound")
    average_value = models.FloatField(null=True, blank=True, help_text="Average value calculated from test data")
    unit = models.CharField(max_length=50)
    additional_information = models.JSONField(null=True, blank=True, help_text="Additional metadata and statistics as JSON")

    def __str__(self):
        return f"{self.name} ({self.unit})"


class BiomarkerTest(models.Model):
    """A test session — groups multiple biomarker results recorded at the same time."""

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.SET_NULL, null=True, blank=True, related_name="biomarker_tests")
    barcode_assignment = models.ForeignKey("KitBarcodeAssignment", on_delete=models.SET_NULL, null=True, blank=True, related_name="biomarker_tests")
    data = models.JSONField(blank=True, null=True, help_text="Legacy raw data")
    recorded_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        client_name = self.client if self.client else "Unknown"
        return f"Test for {client_name} on {self.recorded_at}"


class BiomarkerResult(models.Model):
    """Individual biomarker value from a test session."""

    STATUS_CHOICES = [
        ("OPTIMAL", "Optimal"),
        ("NORMAL", "Normal"),
        ("LOW", "Low"),
        ("HIGH", "High"),
    ]

    id = models.AutoField(primary_key=True)
    test = models.ForeignKey(BiomarkerTest, on_delete=models.CASCADE, related_name="results")
    biomarker = models.ForeignKey(Biomarker, on_delete=models.CASCADE, related_name="results")
    value = models.FloatField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("test", "biomarker")

    def save(self, *args, **kwargs):
        """Auto-compute status based on biomarker ranges."""
        if not self.status:
            bm = self.biomarker
            if bm.optimal_min is not None and bm.optimal_max is not None:
                if bm.optimal_min <= self.value <= bm.optimal_max:
                    self.status = "OPTIMAL"
                elif bm.range_min <= self.value <= bm.range_max:
                    self.status = "NORMAL"
                elif self.value < bm.range_min:
                    self.status = "LOW"
                else:
                    self.status = "HIGH"
            else:
                if bm.range_min <= self.value <= bm.range_max:
                    self.status = "NORMAL"
                elif self.value < bm.range_min:
                    self.status = "LOW"
                else:
                    self.status = "HIGH"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.biomarker.name}: {self.value} {self.biomarker.unit} ({self.status})"


class PaymentInfo(models.Model):
    """Card payment details (only last 4 digits stored for security)."""

    PAYMENT_STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("COMPLETED", "Completed"),
        ("FAILED", "Failed"),
        ("REFUNDED", "Refunded"),
    ]

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="payments")
    cardholder_name = models.CharField(max_length=200)
    card_last_four = models.CharField(max_length=4, help_text="Last 4 digits of card number")
    card_brand = models.CharField(max_length=50, blank=True, help_text="e.g. Visa, Mastercard")
    expiry_month = models.PositiveSmallIntegerField()
    expiry_year = models.PositiveSmallIntegerField()
    payment_method = models.CharField(max_length=100, default="card")
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default="PENDING")
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, null=True, help_text="Stripe PaymentIntent ID")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Payment •••• {self.card_last_four} – ${self.amount} ({self.payment_status})"


class BillingAddress(models.Model):
    """Billing address associated with a payment."""

    id = models.AutoField(primary_key=True)
    payment = models.OneToOneField(PaymentInfo, on_delete=models.CASCADE, related_name="billing_address")
    street_address = models.CharField(max_length=300)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    zip_code = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.street_address}, {self.city}, {self.state} {self.zip_code}"

class ShippingAddress(models.Model):
    """Postal addresses for clients (multiple addresses per client)."""

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey(
        "Client",
        on_delete=models.CASCADE,
        related_name="shipping_addresses",
    )
    label = models.CharField(max_length=50, blank=True, help_text="Label like 'Home' or 'Work'")
    street_address = models.CharField(max_length=300)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100, blank=True)
    zip_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, blank=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        label = self.label or "Address"
        return f"{label} — {self.street_address}, {self.city}"


class Purchase(models.Model):
    """Ties a checkout transaction together: client + test kit + payment + billing → order."""

    PURCHASE_STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("COMPLETED", "Completed"),
        ("FAILED", "Failed"),
    ]

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="purchases")
    test_kit = models.ForeignKey("TestKit", on_delete=models.CASCADE, related_name="purchases")
    payment = models.OneToOneField(PaymentInfo, on_delete=models.CASCADE, related_name="purchase")
    order = models.OneToOneField("Order", on_delete=models.SET_NULL, null=True, blank=True, related_name="purchase")
    status = models.CharField(max_length=20, choices=PURCHASE_STATUS_CHOICES, default="PENDING")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Purchase #{self.id} – {self.test_kit.name} for {self.client}"

class Membership(models.Model):
    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE)
    membership_type = models.SmallIntegerField(default=1)
    start_date = models.DateTimeField()
    end_date = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

class ShippingInfo(models.Model):
    id = models.AutoField(primary_key=True)
    order = models.OneToOneField("Order", on_delete=models.CASCADE, related_name="shipping_info", null=True, blank=True)
    date_shipped = models.DateTimeField()
    tracking_number = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class DietLog(models.Model):
    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="diet_logs")
    recall = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Diet log for {self.client} at {self.created_at}"

    @property
    def recorded_at(self):
        return self.created_at


class ExerciseLog(models.Model):
    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="exercise_logs")
    recall = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Exercise log for {self.client} at {self.created_at}"

    @property
    def recorded_at(self):
        return self.created_at


class TestKit(models.Model):
    """Catalog of available test kits (e.g. Premium Test – 650 biomarkers)."""

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=200)
    biomarker_count = models.PositiveIntegerField(default=0)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    active = models.BooleanField(default=True, help_text="Whether this test kit is currently active and available for ordering")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.biomarker_count} biomarkers)"
    
    def get_price_for_quantity(self, quantity: int) -> Decimal:
        """Calculate the final price for a given quantity.

        Pricing tiers were removed; pricing is now linear by unit.
        """
        if quantity < 1:
            quantity = 1
        return self.price * quantity


class Order(models.Model):
    """Represents a placed test-kit order with shipping/tracking info.

    The order has no `status` column. Progress is the fold of its
    `delivery_events`: the kit makes a round trip (warehouse → customer, then
    customer → lab) and each leg is recorded as a `DeliveryEvent`. `status` is
    exposed as a derived property so the API vocabulary is unchanged, but there
    is exactly one source of truth and it cannot drift from the event feed.
    """

    # Retained as the public vocabulary: these are the values `status` can
    # report and that `update_order_status` accepts. They are no longer a
    # column, so they are not enforced by the database.
    STATUS_CHOICES = [
        ("CREATED", "Created"),
        ("SHIPPED", "Shipped"),
        ("IN_TRANSIT", "In Transit"),
        ("OUT_FOR_DELIVERY", "Out for Delivery"),
        ("DELIVERED", "Delivered"),
        ("SAMPLE_SHIPPED", "Sample Shipped"),
        ("SAMPLE_DELIVERED", "Sample Delivered"),
        ("CANCELLED", "Cancelled"),
    ]

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="orders")

    order_number = models.CharField(max_length=50, unique=True)
    order_date = models.DateTimeField(auto_now_add=True)
    quantity = models.PositiveIntegerField(default=1, help_text="Number of kits ordered")
    forward_tracking_number = models.CharField(max_length=100, blank=True)
    return_tracking_number = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-order_date"]

    def __str__(self):
        kit_name = self.test_kit.name if self.test_kit else "No Kit"
        return f"Order {self.order_number} – {kit_name} for {self.client}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        pending = getattr(self, "_pending_barcode_assignment", None)
        if pending:
            pending.order = self
            pending.client = self.client
            if pending.barcode_number.startswith("KIT-TEMP-"):
                pending.barcode_number = f"KIT-{self.order_number}"
            pending.save()
            self._pending_barcode_assignment = None

        # Update client of all assignments to match the order's client
        for assignment in self.barcode_assignments.all():
            if assignment.client_id != self.client_id:
                assignment.client = self.client
                assignment.save(update_fields=["client"])

    @property
    def barcode_assignment(self):
        return self.barcode_assignments.first()

    @barcode_assignment.setter
    def barcode_assignment(self, value):
        if value:
            if self.pk:
                value.order = self
                value.client = self.client
                value.save(update_fields=["order", "client"])
            else:
                self._pending_barcode_assignment = value
        else:
            if self.pk:
                self.barcode_assignments.all().update(order=None)
            else:
                self._pending_barcode_assignment = None

    @property
    def test_kit(self):
        first_assignment = self.barcode_assignments.first() if self.pk else getattr(self, "_pending_barcode_assignment", None)
        return first_assignment.test_kit if first_assignment else None

    @test_kit.setter
    def test_kit(self, value):
        first_assignment = self.barcode_assignments.first() if self.pk else getattr(self, "_pending_barcode_assignment", None)
        if first_assignment:
            first_assignment.test_kit = value
            if first_assignment.pk:
                first_assignment.save(update_fields=["test_kit"])
        else:
            import uuid
            placeholder_barcode = "KIT-TEMP-" + uuid.uuid4().hex[:8].upper()
            assignment = KitBarcodeAssignment(
                test_kit=value,
                barcode_number=placeholder_barcode,
                client=getattr(self, "client", None)
            )
            if self.pk:
                assignment.order = self
                assignment.save()
            else:
                self._pending_barcode_assignment = assignment

    @property
    def tracking_number(self):
        return self.forward_tracking_number

    @tracking_number.setter
    def tracking_number(self, value):
        self.forward_tracking_number = value or ""

    # ---- Derived state -------------------------------------------------
    #
    # The kit's round trip, in order. Everything below reads from this list,
    # so adding a stage is a one-line change.
    #
    #   outbound: we ship a kit to the customer
    #   return:   the customer ships the sample to the lab
    JOURNEY = [
        # (event_type, milestone label, leg)
        ("ORDER_PLACED", "Ordered", "outbound"),
        ("SHIPPED", "Shipped to you", "outbound"),
        ("DELIVERED", "Delivered", "outbound"),
        ("SAMPLE_SHIPPED", "Sample shipped", "return"),
        ("SAMPLE_DELIVERED", "Sample delivered", "return"),
    ]

    # Carrier scans that refine "in transit to the customer" but are not
    # milestones of their own: they collapse onto the SHIPPED stage.
    _ROLLS_UP_TO_SHIPPED = ("IN_TRANSIT", "OUT_FOR_DELIVERY")

    # A few event names differ from the public status vocabulary. Translating
    # here keeps `STATUS_CHOICES` (and therefore every API consumer) unchanged
    # while letting the event feed use its own, more descriptive names.
    _EVENT_TO_STATUS = {"ORDER_PLACED": "CREATED"}

    @classmethod
    def _journey_rank(cls, event_type: str) -> int:
        """Position of an event in the round trip, or -1 if it is not a stage."""
        if event_type in cls._ROLLS_UP_TO_SHIPPED:
            event_type = "SHIPPED"
        for index, (candidate, _label, _leg) in enumerate(cls.JOURNEY):
            if candidate == event_type:
                return index
        return -1

    @property
    def status(self):
        """The furthest stage this order has reached.

        Derived rather than stored: an order is exactly as far along as its
        events say it is. Returns "CREATED" before anything has happened and
        "CANCELLED" if the order was cancelled, which short-circuits the rest.
        """
        furthest = None
        furthest_rank = -1

        for event in self.delivery_events.all():
            if event.event_type == "CANCELLED":
                return "CANCELLED"
            rank = self._journey_rank(event.event_type)
            if rank > furthest_rank:
                furthest_rank = rank
                # Report the precise event (e.g. OUT_FOR_DELIVERY) rather than
                # the stage it rolls up to, so carrier detail is not lost.
                furthest = event.event_type

        if furthest is None:
            return "CREATED"
        return self._EVENT_TO_STATUS.get(furthest, furthest)

    def get_status_display(self) -> str:
        """Human-readable `status`.

        Django only generates this automatically for fields with `choices`;
        `status` is a property now, so it has to be written out by hand to keep
        admin and templates working.
        """
        return dict(self.STATUS_CHOICES).get(self.status, self.status)

    @property
    def progress(self):
        """The round trip as a list of milestones for a progress UI.

        Each entry is `{key, label, leg, done, timestamp}`. A stage counts as
        done once any event at or beyond it has been recorded, so a late
        DELIVERED scan still implies the kit shipped.
        """
        events = list(self.delivery_events.all())
        reached = -1
        stamps: dict[int, object] = {}

        for event in events:
            rank = self._journey_rank(event.event_type)
            if rank < 0:
                continue
            reached = max(reached, rank)
            # Earliest event wins: the stage began when it first happened.
            if rank not in stamps or (event.timestamp and event.timestamp < stamps[rank]):
                stamps[rank] = event.timestamp

        cancelled = any(event.event_type == "CANCELLED" for event in events)

        return [
            {
                "key": key,
                "label": label,
                "leg": leg,
                "done": (not cancelled) and index <= reached,
                "timestamp": stamps.get(index),
            }
            for index, (key, label, leg) in enumerate(self.JOURNEY)
        ]

    def record_event(self, event_type: str, title: str = "", description: str = "", *, complete_previous: bool = True):
        """Advance the order by appending a delivery event.

        This is the only supported way to move an order forward now that there
        is no status column to assign to.
        """
        event = DeliveryEvent.objects.create(
            order=self,
            event_type=event_type,
            title=title or dict(DeliveryEvent.EVENT_TYPES).get(event_type, event_type),
            description=description,
            is_completed=True,
        )

        if complete_previous:
            self.delivery_events.exclude(pk=event.pk).update(is_completed=True)

        return event


class KitBarcodeAssignment(models.Model):
    """Maps a unique kit barcode to the client/test kit that owns it."""

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey(
        "Client",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kit_barcode_assignments",
    )
    order = models.ForeignKey(
        "Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="barcode_assignments",
    )
    test_kit = models.ForeignKey(TestKit, on_delete=models.CASCADE, related_name="barcode_assignments")
    barcode_number = models.CharField(max_length=100, unique=True, db_index=True)
    collected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.order_id and not self.barcode_number.startswith("KIT-"):
            KitBarcodeAssignment.objects.filter(
                order=self.order,
                barcode_number__startswith="KIT-"
            ).delete()

    def __str__(self):
        has_order = getattr(self, "order", None)
        order_label = (self.order.order_number if has_order else "unassigned")
        return f"Barcode {self.barcode_number} – {order_label}"

    @property
    def order_number(self):
        has_order = getattr(self, "order", None)
        return self.order.order_number if has_order else None


class DeliveryEvent(models.Model):
    """A milestone in the kit's round trip.

    Two legs are recorded here: the outbound journey to the customer
    (ORDER_PLACED → SHIPPED → DELIVERED, with optional carrier scans in
    between) and the return journey of the collected sample to the lab
    (SAMPLE_SHIPPED → SAMPLE_DELIVERED). `Order.status` is folded from these.
    """

    EVENT_TYPES = [
        # Outbound: warehouse to customer
        ("ORDER_PLACED", "Order Placed"),
        ("SHIPPED", "Shipped"),
        ("IN_TRANSIT", "In Transit"),
        ("OUT_FOR_DELIVERY", "Out for Delivery"),
        ("DELIVERED", "Delivered"),
        # Return: customer to laboratory
        ("SAMPLE_SHIPPED", "Sample Shipped"),
        ("SAMPLE_DELIVERED", "Sample Delivered"),
        # Terminal
        ("CANCELLED", "Cancelled"),
    ]

    id = models.AutoField(primary_key=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="delivery_events")
    event_type = models.CharField(max_length=20, choices=EVENT_TYPES)
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=500, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    is_completed = models.BooleanField(default=False)

    class Meta:
        ordering = ["timestamp"]

    def __str__(self):
        status = "✓" if self.is_completed else "…"
        return f"[{status}] {self.title} – Order {self.order.order_number}"


class KitCollection(models.Model):
    """Tracks the lifecycle of a kit barcode for a client and order."""

    STATUS_CHOICES = [
        ("CREATED", "Created"),
        ("SHIPPING", "Shipping"),
        ("DELIVERED", "Delivered"),
        ("COLLECTED", "Collected"),
        ("PENDING", "Pending"),
        ("TESTING", "Testing"),
        ("FINISHED", "Finished"),
    ]

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey("Client", on_delete=models.CASCADE, related_name="kit_collections")
    order = models.OneToOneField("Order", on_delete=models.CASCADE, related_name="kit_collection", null=True, blank=True)
    kit_barcode = models.CharField(max_length=100, unique=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="CREATED")
    collected_at = models.DateTimeField(null=True, blank=True)
    step_progress = models.JSONField(default=dict, blank=True, help_text="Detailed progress state for each collection step")
    diet_log = models.OneToOneField("DietLog", on_delete=models.SET_NULL, null=True, blank=True, related_name="kit_collection")
    exercise_log = models.OneToOneField("ExerciseLog", on_delete=models.SET_NULL, null=True, blank=True, related_name="kit_collection")
    shipping_event = models.ForeignKey("ShippingInfo", on_delete=models.SET_NULL, null=True, blank=True, related_name="kit_collections")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Kit collection {self.kit_barcode} – {self.status}"



class Client(models.Model):
    USER_TYPES = [("PROVIDER", "healthcare"), ("INDIVIDUAL", "individual")]
    SECURITY_QUESTIONS = [
        ("PET", "What was the name of your first pet?"),
        ("MOTHER", "What is your mother's maiden name?"),
        ("CITY", "In what city were you born?"),
        ("SCHOOL", "What was the name of your first school?"),
        ("CAR", "What was the make of your first car?"),
    ]
    # link to auth.user
    user = models.OneToOneField("auth.User", on_delete=models.CASCADE, blank=True, null=True)
    security_question = models.CharField(max_length=255, choices=SECURITY_QUESTIONS, blank=True)
    security_answer = models.CharField(max_length=255, blank=True)
    # extra fields
    id = models.AutoField(primary_key=True)
    email = models.EmailField(unique=True)
    first_name = EncryptedCharField(max_length=255, blank=True)
    last_name = EncryptedCharField(max_length=255, blank=True)
    use_custom_key = models.BooleanField(default=False)
    type = models.CharField(max_length=10, choices=USER_TYPES, default="INDIVIDUAL")
    date_of_birth = EncryptedDateField(blank=True, null=True)
    bio = EncryptedTextField(max_length=500, blank=True)
    location = EncryptedCharField(max_length=255, blank=True)
    profile_pic = models.ImageField(upload_to='profile_pics', blank=True)
    gender = EncryptedCharField(max_length=255, blank=True)
    height = EncryptedFloatField(blank=True, null=True)
    weight = EncryptedFloatField(blank=True, null=True)
    ethnicity = EncryptedCharField(max_length=255, blank=True)
    sport = EncryptedCharField(max_length=255, blank=True)
    health_conditions = EncryptedTextField(max_length=255, blank=True)
    dietary_preferences = EncryptedTextField(max_length=255, blank=True)
    allergies = EncryptedTextField(max_length=255, blank=True)
    dietary_typicality = EncryptedIntegerField(null=True, blank=True, help_text="How typical the 24-hour recall is on a 5-level scale from unusual to always")
    dietary_preference_mode = EncryptedCharField(max_length=255, blank=True, help_text="Whether the client wants similar or different recommendations")
    preferred_cuisines = EncryptedTextField(blank=True)
    avoided_cuisines = EncryptedTextField(blank=True)
    weekly_exercise_routine = EncryptedTextField(blank=True)
    exercise_days_per_week = EncryptedIntegerField(null=True, blank=True)
    exercise_types = EncryptedTextField(blank=True)
    provider_notes = EncryptedTextField(blank=True)
    fitness_goal = EncryptedCharField(max_length=255, blank=True)
    nutritional_goal = EncryptedTextField(blank=True)
    # Referral system
    referral_code = models.CharField(
        max_length=16, unique=True, blank=True, null=True,
        help_text="Unique code used for provider referral links. Auto-generated for PROVIDER accounts."
    )
    referred_by = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="referred_patients",
        help_text="The provider who referred this patient."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        """Auto-generate referral_code for PROVIDER accounts if not already set."""
        if self.type == "PROVIDER" and not self.referral_code:
            self.referral_code = uuid.uuid4().hex[:10].upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Client {self.id}"

    @staticmethod
    def get_client_by_email(email) -> "Client":
        """
        Retrieve a Client object by email.
        Returns the Client instance if found, else None.
        """
        return Client.objects.filter(email=email).first()

    @staticmethod
    def get_client_by_id(client_id) -> "Client":
        """
        Retrieve a Client object by ID.
        Returns the Client instance if found, else None.
        """
        return Client.objects.filter(id=client_id).first()


class MealPlan(models.Model):
    """Represents a meal plan associated with a client and a list of meals.

    This model stores meal plan details, including the client, description, and meals for a specific timestamp.
    """

    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    id = models.AutoField(primary_key=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    meals = models.TextField(help_text="JSON or comma-separated list of meals")
    weekly_schedule = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured 7-day meal schedule and ISO-week completions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"<MealPlan for client {self.client} for time {self.timestamp}: {self.meals}>"

    @staticmethod
    def get_meal_plans_by_client_and_date(
        client_id, start_date=None, end_date=None
    ) -> "models.QuerySet":
        """
        Retrieve MealPlan objects for a client within a date range.
        If no date range is provided, defaults to current week.
        Returns a QuerySet of MealPlan instances.
        """
        now = timezone.now()
        if start_date is None or end_date is None:
            # Get start and end of current week (Monday to Sunday)
            start_of_week = now - timedelta(days=now.weekday())
            start_of_week = start_of_week.replace(hour=0, minute=0, second=0, microsecond=0)
            end_of_week = start_of_week + timedelta(
                days=6, hours=23, minutes=59, seconds=59
            )
            start_date = start_of_week
            end_date = end_of_week
        return MealPlan.objects.filter(
            client_id=client_id, timestamp__range=(start_date, end_date)
        )

    @staticmethod
    def add_meal_plan(client, meals):
        pass


class Recommendation(models.Model):
    """Personalized recommendations for a client."""

    STATUS_CHOICES = [
        ("DRAFT", "AI Draft Generated"),
        ("PENDING_REVIEW", "Pending Doctor Review"),
        ("REVISING", "AI Revising"),
        ("APPROVED", "Approved"),
    ]

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="recommendations")
    biomarker_test = models.ForeignKey("BiomarkerTest", on_delete=models.CASCADE, related_name="recommendations", null=True, blank=True)
    
    text = models.CharField(max_length=500, blank=True, help_text="Fallback or summary recommendation text")
    
    dietary_draft = models.JSONField(blank=True, null=True, help_text="AI generated initial diet plan")
    exercise_draft = models.JSONField(blank=True, null=True, help_text="AI generated initial exercise plan")
    
    doctor_feedback = models.TextField(blank=True, help_text="Doctor feedback to AI for adjustments")
    doctor_notes = models.TextField(blank=True, help_text="Additional public notes from doctor directly to patient")
    
    dietary_final = models.JSONField(blank=True, null=True, help_text="Refined final diet plan")
    exercise_final = models.JSONField(blank=True, null=True, help_text="Refined final exercise plan")
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="DRAFT")
    approved_by = models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, blank=True, limit_choices_to={'type': 'PROVIDER'}, related_name="approved_recommendations")
    approved_at = models.DateTimeField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Recommendation ({self.status}) for {self.client}"


class BiomarkerReport(models.Model):
    """A textual report spanning one or more biomarker tests."""

    primary_id = models.AutoField(primary_key=True)
    report = models.TextField(help_text="Textual report content")
    created_at = models.DateTimeField(auto_now_add=True)
    client = models.ForeignKey(
        "Client", 
        on_delete=models.CASCADE, 
        related_name="biomarker_reports"
    )
    test_ids = models.JSONField(
        default=list, 
        blank=True, 
        help_text="List of BiomarkerTest IDs in chronological order"
    )

    def __str__(self):
        return f"Report {self.primary_id} for {self.client} ({self.created_at.date()})"

class ExercisePlan(models.Model):
    """Represents a structured exercise plan for a client with individual workouts and activities."""

    id = models.AutoField(primary_key=True)
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="exercise_plans")
    biomarker_test = models.ForeignKey("BiomarkerTest", on_delete=models.SET_NULL, null=True, blank=True, related_name="exercise_plans")
    summary = models.TextField(blank=True, help_text="Exercise programming overview")
    frequency = models.CharField(max_length=100, blank=True, help_text="e.g. 3-4 sessions per week")
    activities = models.JSONField(default=list, blank=True, help_text="List of individual exercise activities")
    precautions = models.JSONField(default=list, blank=True, help_text="List of safety precautions")
    weekly_schedule = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured 7-day workout schedule and ISO-week completions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"ExercisePlan #{self.id} for {self.client}"


class Notification(models.Model):
    KIND_CHOICES = [
        ("general", "General"),
        ("report", "Report"),
        ("order", "Order"),
        ("recommendation", "Recommendation"),
        ("system", "System"),
    ]

    recipient = models.ForeignKey(
        "Client",
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_notifications",
    )
    title = models.CharField(max_length=200)
    body = models.TextField()
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="general")
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"], name="core_notif_recipient_idx"),
        ]

    def __str__(self):
        return f"Notification {self.id} for {self.recipient_id} ({self.kind})"


class TemporaryPassword(models.Model):
    """Short-lived hashed temporary password issued via email for password recovery."""

    user = models.OneToOneField(
        "auth.User",
        on_delete=models.CASCADE,
        related_name="temporary_password",
    )
    password_hash = models.CharField(max_length=255)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_expired(self):
        return timezone.now() >= self.expires_at

    def __str__(self):
        return f"TemporaryPassword for user {self.user_id}"


class ProviderNote(models.Model):
    """Encrypted clinical or general notes taken by a provider on the provider dashboard."""

    CATEGORY_CHOICES = [
        ("GENERAL", "General"),
        ("FOLLOW_UP", "Follow-up"),
        ("NUTRITION", "Nutrition"),
        ("BIOMARKERS", "Biomarkers"),
    ]

    provider = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name="authored_notes",
    )
    patient = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name="clinical_notes",
        null=True,
        blank=True,
    )
    title = EncryptedCharField(max_length=255, blank=True)
    content = EncryptedTextField()
    category = models.CharField(
        max_length=32,
        choices=CATEGORY_CHOICES,
        default="GENERAL",
    )
    pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pinned", "-updated_at", "-id"]
        indexes = [
            models.Index(fields=["provider", "-pinned", "-updated_at"], name="core_provnote_provider_idx"),
            models.Index(fields=["provider", "patient"], name="core_provnote_patient_idx"),
        ]

    def __str__(self):
        target = f"patient {self.patient_id}" if self.patient_id else "general"
        return f"ProviderNote {self.id} by {self.provider_id} ({target})"

