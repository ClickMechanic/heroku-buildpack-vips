#include <libde265/de265.h>

#include <stdint.h>
#include <stdio.h>
#include <vector>

// Feeds length-prefixed HEVC NAL units to libde265 the same way libheif 1.10.0
// does in libde265_v1_push_data (4-byte big-endian sizes, then de265_push_NAL),
// with the same decoder options libheif sets before decoding a HEIC image.
int main(int argc, char** argv) {
  if (argc < 2) {
    return 2;
  }

  FILE* f = fopen(argv[1], "rb");
  if (!f) {
    perror("open");
    return 2;
  }
  if (fseek(f, 0, SEEK_END) != 0) {
    return 2;
  }
  long n = ftell(f);
  if (n < 0) {
    return 2;
  }
  if (fseek(f, 0, SEEK_SET) != 0) {
    return 2;
  }

  std::vector<uint8_t> data(static_cast<size_t>(n));
  if (n > 0 && fread(data.data(), 1, data.size(), f) != data.size()) {
    return 2;
  }
  fclose(f);

  de265_decoder_context* ctx = de265_new_decoder();
  de265_set_parameter_bool(ctx, DE265_DECODER_PARAM_DISABLE_DEBLOCKING, 1);
  de265_set_parameter_bool(ctx, DE265_DECODER_PARAM_DISABLE_SAO, 1);
  if (de265_start_worker_threads(ctx, 1) != DE265_OK) {
    fprintf(stderr, "failed to start decoder thread\n");
    return 2;
  }

  size_t ptr = 0;
  int nals = 0;
  while (ptr + 4 <= data.size()) {
    uint32_t nal_size = (uint32_t)data[ptr] << 24 |
                        (uint32_t)data[ptr + 1] << 16 |
                        (uint32_t)data[ptr + 2] << 8 |
                        (uint32_t)data[ptr + 3];
    ptr += 4;
    if (nal_size > data.size() - ptr) {
      fprintf(stderr, "truncated nal\n");
      return 2;
    }
    de265_push_NAL(ctx, data.data() + ptr, (int)nal_size, 0, nullptr);
    ptr += nal_size;
    nals++;
  }
  fprintf(stderr, "pushed %d nals\n", nals);

  de265_flush_data(ctx);

  int more = 0;
  de265_error err = DE265_OK;
  int pics = 0;
  do {
    err = de265_decode(ctx, &more);
    if (err != DE265_OK) {
      fprintf(stderr, "decode error %d %s more=%d\n", err, de265_get_error_text(err), more);
      break;
    }
    const de265_image* img = de265_get_next_picture(ctx);
    if (img) {
      pics++;
      fprintf(stderr, "picture %d %dx%d\n", pics,
              de265_get_image_width(img, 0),
              de265_get_image_height(img, 0));
      de265_release_next_picture(ctx);
    }
  } while (more);

  fprintf(stderr, "done pics=%d err=%d\n", pics, err);
  de265_free_decoder(ctx);
  return 0;
}
