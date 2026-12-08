volatile unsigned char value;
void main(void) {
 value = 1;
 value = 2;
 for (;;) value++;
}
